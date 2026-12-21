"""SFTP v3 over the user's OpenSSH transport."""
import io
import stat
import struct
from contextlib import contextmanager


def u32(n):
    return struct.pack('>I', n)


def string(value):
    data = value.encode('utf8') if isinstance(value, str) else value
    return u32(len(data)) + data


class Packet(io.BytesIO):
    def take(self, n):
        if n > 4 << 20:
            raise OSError('SFTP packet too large')
        data = self.read(n)
        if len(data)!=n:
            raise OSError('SFTP short packet')
        return data

    def uint(self):
        return int.from_bytes(self.take(4),'big')

    def string(self):
        return self.take(self.uint())

    def attrs(self):
        flags=self.uint()
        size=int.from_bytes(self.take(8),'big') if flags&1 else None
        if flags&2: self.take(8)
        mode=self.uint() if flags&4 else 0
        mtime=0
        if flags&8:
            self.uint()
            mtime=self.uint()
        if flags&0x80000000:
            for _ in range(self.uint()):
                self.string()
                self.string()
        return size,mtime,mode


class SFTP:
    def __init__(self, proc, extensions):
        self.proc=proc
        self.extensions=extensions
        self.seq=0
        self.send(1,u32(3))
        version=self.recv()
        if version.take(1)!=b'\x02' or version.uint()!=3:
            raise OSError('SFTP v3 unavailable')

    def send(self, kind, payload):
        self.proc.stdin.write(u32(1+len(payload))+bytes([kind])+payload)
        self.proc.stdin.flush()

    def recv(self):
        head=self.proc.stdout.read(4)
        if len(head)!=4: raise OSError('SFTP disconnected')
        size=int.from_bytes(head,'big')
        if not 1<=size<=4<<20: raise OSError('Invalid SFTP frame')
        data=self.proc.stdout.read(size)
        if len(data)!=size: raise OSError('Incomplete SFTP frame')
        return Packet(data)

    def request(self,kind,payload):
        self.seq=(self.seq+1)&0xffffffff
        self.send(kind,u32(self.seq)+payload)
        return self.seq

    def response(self):
        p=self.recv()
        return p.take(1)[0],p.uint(),p

    def rpc(self, kind, payload, expected, eof=False):
        ident=self.request(kind,payload)
        reply,seq,p=self.response()
        if seq!=ident: raise OSError('SFTP sequence mismatch')
        if reply==101:
            code=p.uint()
            if eof and code==1: return None
            if code==0 and expected==101: return p
            raise ValueError({2:'文件或目录不存在',3:'没有访问权限'}.get(code,'SFTP 读取失败')+' ('+str(code)+')')
        if reply!=expected: raise OSError('SFTP response mismatch')
        return p

    @contextmanager
    def handle(self,path,directory=False):
        msg=string(path)
        result=self.rpc(11,msg,102) if directory else self.rpc(3,msg+u32(1)+u32(0),102)
        h=string(result.string())
        try:
            yield h
        finally:
            self.rpc(4,h,101)

    def listing(self,path,all_files=False):
        rows=[]
        with self.handle(path,True) as h:
            seen=0
            while True:
                packet=self.rpc(12,h,104,True)
                if packet is None: break
                count=packet.uint()
                if count==0: break
                seen+=count
                if seen>250002: raise ValueError('目录过大，请直接输入文件路径')
                for _ in range(count):
                    name=packet.string().decode('utf8','replace')
                    packet.string()
                    size,_,mode=packet.attrs()
                    if name in ('.','..') or '/' in name or stat.S_ISLNK(mode): continue
                    folder=stat.S_ISDIR(mode)
                    if all_files or folder or name.lower().endswith(self.extensions):
                        rows.append([name,folder])
        return rows

    @staticmethod
    def key(packet):
        size,mtime,mode=packet.attrs()
        if size is None or (stat.S_IFMT(mode) and not stat.S_ISREG(mode)):
            raise ValueError('请选择普通文件')
        return [size,mtime*1000000000,0]

    def ranges(self,h,spans):
        # Bound outstanding requests and preserve order even for reordered replies.
        jobs=[]
        for pos,n in spans:
            for off in range(0,n,32768):
                jobs.append((pos+off,min(32768,n-off)))
        result=bytearray()
        for start in range(0,len(jobs),24):
            batch=jobs[start:start+24]
            pending={self.request(5,h+struct.pack('>QI',pos,n)):i for i,(pos,n) in enumerate(batch)}
            chunks=[None]*len(batch)
            while pending:
                kind,seq,p=self.response()
                if kind!=103 or seq not in pending: raise OSError('SFTP read failed')
                chunks[pending.pop(seq)]=p.string()
            for chunk,(pos,n) in zip(chunks,batch):
                while 0<len(chunk)<n:
                    more=self.rpc(5,h+struct.pack('>QI',pos+len(chunk),n-len(chunk)),103).string()
                    if not more: raise OSError('SFTP short read')
                    chunk+=more
                if len(chunk)!=n: raise OSError('SFTP wrong length')
                result.extend(chunk)
        return bytes(result)

    def publish(self, path, payload):
        """Use only on a dedicated transport. No retry of ambiguous writes."""
        import secrets
        tmp = path.rsplit('/',1)[0]+'/.scp-'+secrets.token_hex(16)+'.part'
        # WRITE | CREAT | EXCL, owner read/write only.
        result = self.rpc(3,string(tmp)+u32(2|8|32)+u32(4)+u32(0o600),102)
        h = string(result.string())
        try:
            for base in range(0,len(payload),524288):
                pending = set()
                for offset in range(base,min(len(payload),base+524288),32768):
                    packet=h+struct.pack('>Q',offset)+string(payload[offset:offset+32768])
                    pending.add(self.request(6,packet))
                failed = False
                while pending:
                    kind,seq,p = self.response()
                    if seq not in pending or kind!=101:
                        raise OSError('SFTP 写入响应无效')
                    pending.remove(seq)
                    if p.uint()!=0:
                        failed = True
                if failed:
                    raise ValueError('写入失败，请检查目录权限和可用空间')
            if self.key(self.rpc(8,h,105))[0]!=len(payload):
                raise ValueError('远程文件大小校验失败')
            self.rpc(4,h,101)
            h = None
            # Standard v3 RENAME rejects existing targets. Do not use posix-rename.
            try:
                self.rpc(18,string(tmp)+string(path),101)
            except ValueError as exc:
                raise ValueError('无法保存，请换一个未使用的文件名，并检查目录权限') from exc
        except ValueError:
            if h is not None:
                self.rpc(4,h,101)
            self.rpc(13,string(tmp),101)
            raise

    def call(self,op,path,params):
        if op=='home':
            p=self.rpc(16,string('.'),104)
            if p.uint()!=1: raise ValueError('无法读取主目录')
            return p.string().decode('utf8')
        if op in ('list','companions'): return self.listing(path,op=='companions')
        if op=='stat': return self.key(self.rpc(17,string(path),105))
        if op not in ('read','ranges'): raise ValueError('OPENSLIDE_MISSING')
        key=params['key']
        if op=='read':
            offset=params['offset']
            spans=[(offset,min(params['size'],max(0,key[0]-offset)))]
        else: spans=params['spans']
        if (len(spans)>512 or sum(n for _,n in spans)>4194304
            or any(pos<0 or n<0 or pos+n>key[0] for pos,n in spans)):
            raise ValueError('SFTP 读取范围无效')
        with self.handle(path) as h:
            if self.key(self.rpc(8,h,105))!=key: raise ValueError('Slide changed. Reopen it.')
            result=self.ranges(h,spans)
            if self.key(self.rpc(8,h,105))!=key: raise ValueError('Slide changed. Reopen it.')
            return result
