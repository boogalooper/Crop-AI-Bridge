"""Export the GeoCalib Pinhole up-vector decoder for CPU ONNX Runtime."""
import argparse
from types import MethodType

import torch
from geocalib.extractor import GeoCalib
from geocalib.modules import NMF2D


class UpField(torch.nn.Module):
    def __init__(self, model):
        super().__init__()
        self.backbone = model.backbone
        self.low_level = model.ll_enc
        self.decoder = model.perspective_decoder.up_head

    def forward(self, image):
        features = {'hl': self.backbone({'image': image})['features'],
                    'll': self.low_level({'image': image})['features']}
        result = self.decoder({'features': features})
        return result['up_field'], result['up_confidence']


def fixed_bases(self, batch, groups, depth, rank, device):
    return self.export_bases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('checkpoint')
    parser.add_argument('output')
    args = parser.parse_args()
    torch.set_num_threads(2)
    torch.manual_seed(42)
    model = UpField(GeoCalib(args.checkpoint).model).eval()
    for module in model.modules():
        if isinstance(module, NMF2D):
            # Batch size is fixed to 1. Freeze the upstream random NMF start.
            bases = module._build_bases(1,module.S,512,module.R,'cpu')
            module.register_buffer('export_bases', bases)
            module._build_bases = MethodType(fixed_bases,module)
    with torch.inference_mode():
        torch.onnx.export(model,torch.zeros((1,3,320,480)),args.output,opset_version=17,
                          input_names=['image'],output_names=['up_field','up_confidence'],
                          dynamic_axes={'image':{2:'height',3:'width'},
                                        'up_field':{2:'height',3:'width'},
                                        'up_confidence':{1:'height',2:'width'}},
                          dynamo=False)


if __name__ == '__main__':
    main()
