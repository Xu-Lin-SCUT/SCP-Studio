import hashlib
import numpy as np


def load(root, spec):
    import onnxruntime as ort
    weights=(root/'versatile_he.onnx').read_bytes()
    if hashlib.sha256(weights).hexdigest()!='c3b0da818e7ba529a6f9e4ff8b4a91a3c68c96a240dc85bea1a58eb532db0f36':
        raise ValueError('HE 权重校验失败')
    opt=ort.SessionOptions()
    opt.intra_op_num_threads=spec['cpus']
    opt.inter_op_num_threads=1
    cuda=spec.get('device')=='cuda'
    provider='CUDAExecutionProvider' if cuda else 'CPUExecutionProvider'
    if provider not in ort.get_available_providers():
        raise ValueError('所选环境仅支持 CPU，请换用含 onnxruntime-gpu 的环境')
    net=ort.InferenceSession(weights,sess_options=opt,providers=[provider])
    if net.get_providers()[0]!=provider:
        raise ValueError('无法启用 CUDA，请检查驱动和 cuDNN')
    net.disable_fallback()
    def predict(images):
        result=[]
        for im in images:
            lo,hi=np.percentile(im,[1,99.8])
            if hi<=lo:
                result.append(0.)
                continue
            a=(im.astype('f4')-np.float32(lo))/np.float32(hi-lo)
            a=np.pad(a,((0,-len(a)%16),(0,-len(a)%16),(0,0)),mode='reflect')
            prob=net.run([net.get_outputs()[0].name],{'image':np.ascontiguousarray(a.transpose(2,0,1)[None])})[0]
            result.append(float(prob[0,0,:(len(im)+1)//2,:(len(im)+1)//2].mean()))
        return result
    return predict
