"""1aurent/resnet18.tiatoolbox-kather100k, CC BY 4.0. RGB / 255."""
import hashlib
import numpy as np


def load(root,spec):
    import torch
    from torchvision.models import resnet18
    from safetensors.torch import load_file
    weights=root/'model.safetensors'
    if hashlib.sha256(weights.read_bytes()).hexdigest()!='87350a7d70871d6c349fda3112ab896b879d1c82e889ed70fc398f02be48ebd7':
        raise ValueError('Kather 权重校验失败')
    device=spec['device']
    net=resnet18(weights=None,num_classes=9)
    net.load_state_dict(load_file(str(weights)))
    net.to(device).eval()
    @torch.inference_mode()
    def predict(images):
        x=torch.from_numpy(images).to(device).permute(0,3,1,2).float()/255
        if x.shape[-1]!=224:
            x=torch.nn.functional.interpolate(x,size=(224,224),mode='bicubic',align_corners=False,antialias=True)
        return net(x).softmax(1)[:,spec['classIndex']].cpu().numpy()
    return predict
