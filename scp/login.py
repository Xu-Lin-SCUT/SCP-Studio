"""Password SSH. Keep only live transports, never store the credentials."""
import base64
import hashlib
import re
import socket
import sqlite3
import subprocess
import threading
import time
from contextlib import closing
from . import data

sessions = {}
lock = threading.RLock()


def logout(host, expected=None):
    with lock:
        old = sessions.get(host)
        if old and (expected is None or expected is old[0]):
            sessions.pop(host)
            old[1].cancel()
            old[0].close()


def active(host):
    with lock:
        entry = sessions.get(host)
        if entry and entry[2] > time.monotonic() and entry[0].is_active():
            return entry[0]
        logout(host)
    raise ValueError('密码会话已过期或中断，请在 SSH 窗口重新登录')


def profiles():
    with closing(sqlite3.connect(data.DB)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS ssh_password_hosts (id TEXT PRIMARY KEY, address TEXT, port INTEGER, username TEXT, fingerprint TEXT)')
        rows = db.execute('SELECT id,address,port,username FROM ssh_password_hosts').fetchall()
    with lock:
        return [dict(host=h,address=a,port=p,user=u,
                     seconds=max(0,int(sessions[h][2]-time.monotonic())) if h in sessions and sessions[h][0].is_active() else 0)
                for h,a,p,u in rows]


def login(q):
    import paramiko
    addr, user, port = q['address'].strip(), q['user'].strip(), int(q['port'])
    minutes = int(q.get('minutes',30))
    if (not re.fullmatch(r'[a-zA-Z0-9_.:-]{1,253}',addr) or not 1<=port<=65535
            or not re.fullmatch(r'[^\s\x00-\x1f]{1,128}',user) or minutes not in (15,30,60,1440)):
        raise ValueError('请检查 IP 或域名、端口、用户名和会话时长')
    host = 'pwd-'+hashlib.sha256(f'{user}@[{addr}]:{port}'.encode()).hexdigest()[:24]
    profiles()
    t = paramiko.Transport(socket.create_connection((addr,port),timeout=10))
    try:
        t.auth_timeout=15
        t.start_client(timeout=12)
        key=t.get_remote_server_key()
        digest='SHA256:'+base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip('=')
        known=paramiko.HostKeys()
        path=data.Path.home()/'.ssh'/'known_hosts'
        if path.exists():
            known.load(str(path))
        name=addr if port==22 else f'[{addr}]:{port}'
        with closing(sqlite3.connect(data.DB)) as db, db:
            previous=db.execute('SELECT fingerprint FROM ssh_password_hosts WHERE address=? AND port=?',(addr,port)).fetchall()
            if any(fp!=digest for fp, in previous) or (name in known and not known.check(name,key)):
                raise ValueError('服务器指纹与已知记录不同，已阻止登录。请联系管理员核对。')
            if not previous and name not in known and q.get('fingerprint')!=digest:
                return dict(fingerprint=digest)
            if not q.get('password'):
                raise ValueError('请输入密码')
            try:
                t.auth_password(user,q.pop('password'),fallback=False)
            except paramiko.AuthenticationException:
                raise ValueError('密码认证失败，请核对账号密码及服务器是否允许密码登录') from None
            t.auth_handler.password=None
            if not t.is_authenticated():
                raise ValueError('服务器要求额外认证，请使用 OpenSSH 配置')
            db.execute('INSERT OR REPLACE INTO ssh_password_hosts VALUES(?,?,?,?,?)',(host,addr,port,user,digest))
        t.set_keepalive(30)
        timer=threading.Timer(minutes*60,logout,args=(host,t))
        timer.daemon=True
        with lock:
            logout(host)
            sessions[host]=(t,timer,time.monotonic()+minutes*60)
            timer.start()
            t=None
        return dict(host=host)
    finally:
        if t is not None:t.close()


def password_host(host):
    return bool(re.fullmatch('pwd-[0-9a-f]{24}',host))


class Channel:
    def __init__(self, host, command=None, timeout=60):
        import paramiko
        try:
            self.ch=active(host).open_session(timeout=12)
            self.ch.settimeout(timeout)
            self.ch.set_combine_stderr(False)
            watchdog=threading.Timer(12,self.ch.close)
            watchdog.daemon=True
            watchdog.start()
            try:
                if command is None:self.ch.invoke_subsystem('sftp')
                else:self.ch.exec_command(command)
            finally:
                watchdog.cancel()
        except (paramiko.SSHException,EOFError) as e:
            if hasattr(self,'ch'):self.ch.close()
            raise OSError('SSH 通道不可用') from e
        # Paramiko closes its buffer again on collection. Make teardown
        # idempotent when a timeout, logout and normal close coincide.
        from paramiko.channel import ChannelStdinFile, ChannelFile
        class Once:
            def close(self):
                if not self.closed:
                    super().close()
        class Writer(Once,ChannelStdinFile):pass
        class Reader(Once,ChannelFile):pass
        self.stdin=Writer(self.ch,'wb',0)
        self.stdout=Reader(self.ch,'rb')
    def kill(self):
        self.ch.close()
        self.stdout.close()
        self.stdin.close()
    def poll(self):
        return 0 if self.ch.closed else None
    def __enter__(self):return self
    def __exit__(self,*args):self.kill()


def run(host,cmd,payload,timeout):
    if not password_host(host):
        from .remote import external_environment
        return subprocess.run(cmd,env=external_environment(),input=payload,capture_output=True,timeout=timeout,
                              creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    with Channel(host,cmd[-1],timeout) as proc:
        timer=threading.Timer(timeout,proc.kill)
        timer.start()
        try:
            err=proc.ch.makefile_stderr('rb')
            tail=bytearray()
            def drain():
                while part:=err.read(8192):
                    tail.extend(part)
                    del tail[:-4096]
            worker=threading.Thread(target=drain,daemon=True)
            worker.start()
            proc.stdin.write(payload)
            proc.stdin.close()
            out=proc.stdout.read()
            code=proc.ch.recv_exit_status()
            worker.join(1)
            return subprocess.CompletedProcess(cmd,code,out,bytes(tail))
        finally:
            timer.cancel()
