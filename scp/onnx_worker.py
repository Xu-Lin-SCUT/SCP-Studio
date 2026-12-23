import numpy as np
import io,sys,json,hashlib
PROVIDERS={'cpu':'CPUExecutionProvider','cuda':'CUDAExecutionProvider','directml':'DmlExecutionProvider','coreml':'CoreMLExecutionProvider','rocm':'ROCMExecutionProvider'}

def create_session(ort,raw,device,opts):
    key=PROVIDERS.get(device)
    if key not in ort.get_available_providers():
        raise ValueError('当前环境不支持所选设备')
    if device=='directml':
        opts.enable_mem_pattern=False
        opts.execution_mode=ort.ExecutionMode.ORT_SEQUENTIAL
    engine=ort.InferenceSession(raw,sess_options=opts,providers=[key])
    engine.disable_fallback()
    if engine.get_providers()[0]!=key:
        raise ValueError('设备初始化失败，请检查驱动和运行环境或改用 CPU')
    return engine

def candidates(model,pixels,grid,threshold):
    # Reflect at image boundaries and discard context predictions, so that each
    # grid point belongs to exactly one tile. Suppression crosses tile seams.
    height,width=pixels.shape[:2]
    halo=48
    padded=np.pad(pixels,((halo,halo+(-height)%256),(halo,halo+(-width)%256),(0,0)),mode='reflect')
    centers=[];sizes=[];scores=[]
    for top in range(0,height,256):
        for left in range(0,width,256):
            block=padded[top:top+256+2*halo,left:left+256+2*halo]
            prob,dist=model.run(None,{'image':np.ascontiguousarray(block.transpose(2,0,1)[None])})
            start=halo//grid
            rows,cols=np.nonzero(prob[0,0,start:start+256//grid,start:start+256//grid]>threshold)
            x=left+cols*grid
            y=top+rows*grid
            keep=(x<width)&(y<height)
            centers.append(np.column_stack((x[keep],y[keep])))
            u,v=rows[keep]+start,cols[keep]+start
            scores.append(prob[0,0,u,v])
            sizes.append(dist[0,:,u,v])
    return np.concatenate(centers),np.maximum(.001,np.concatenate(sizes)),np.concatenate(scores)



if __name__=="__main__":
    import onnxruntime as ort
    if len(sys.argv)==1:
        print(json.dumps([ort.__version__,ort.get_available_providers()]))
    else:
        _,path,digest,device,grid,threshold=sys.argv
        raw=open(path,'rb').read()
        if hashlib.sha256(raw).hexdigest()!=digest:raise ValueError('模型校验失败')
        opts=ort.SessionOptions()
        opts.intra_op_num_threads=2
        opts.inter_op_num_threads=1
        engine=create_session(ort,raw,device,opts)
        pixels=np.load(io.BytesIO(sys.stdin.buffer.read()),allow_pickle=False)
        out=io.BytesIO()
        np.savez(out,*candidates(engine,pixels,int(grid),float(threshold)))
        sys.stdout.buffer.write(out.getvalue())
