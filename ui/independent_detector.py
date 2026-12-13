"""VaporLock's from-scratch multi-class detector and its native ONNX output contract."""
import copy
import json
import math
import os
from pathlib import Path
import tempfile
import unicodedata

import torch
from torch import nn
from torch.nn import functional as F


ARCHITECTURE = 'vaporlock-grid-v1'
STRIDES = (8, 16, 32)


class _BatchNorm(nn.BatchNorm2d):
    def forward(self, x):
        # An individual 32x32 training image has one value per channel at the coarsest scale.
        if self.training and x.shape[0] * x.shape[2] * x.shape[3] == 1:
            return F.batch_norm(x, self.running_mean, self.running_var, self.weight, self.bias,
                                training=False, eps=self.eps)
        return super().forward(x)


def _conv(inputs, outputs, kernel=3, stride=1):
    return nn.Sequential(nn.Conv2d(inputs, outputs, kernel, stride, kernel//2, bias=False),
                         _BatchNorm(outputs), nn.ReLU(inplace=True))


class _Stage(nn.Module):
    def __init__(self, inputs, outputs):
        super().__init__()
        self.down = _conv(inputs, outputs, stride=2)
        self.residual = nn.Sequential(_conv(outputs, outputs//2, 1), _conv(outputs//2, outputs))

    def forward(self, x):
        x = self.down(x)
        return x + self.residual(x)


class Detector(nn.Module):
    """Input is RGB BCHW float in [0,1]. Outputs are pixel xywh and one probability per class."""
    def __init__(self, num_classes):
        super().__init__()
        if type(num_classes) is not int or not 1 <= num_classes <= 1024:
            raise ValueError('Choose between 1 and 1024 detector classes.')
        self.num_classes = num_classes
        self.stem = nn.Sequential(_conv(3, 16, stride=2), _Stage(16, 24))
        self.fine = _Stage(24, 40)
        self.medium = _Stage(40, 64)
        self.coarse = _Stage(64, 96)
        self.lateral = nn.ModuleList([_conv(c, 48, 1) for c in (40, 64, 96)])
        self.heads = nn.ModuleList([
            nn.Sequential(_conv(48, 48), nn.Conv2d(48, 4 + num_classes, 1)) for _ in STRIDES])
        for head in self.heads:
            nn.init.normal_(head[-1].weight, std=.01)
            nn.init.zeros_(head[-1].bias)
            with torch.no_grad():
                head[-1].bias[4:].fill_(math.log(.01/.99))

    def _levels(self, images):
        fine = self.fine(self.stem(images))
        medium = self.medium(fine)
        coarse = self.lateral[2](self.coarse(medium))
        medium = self.lateral[1](medium) + F.interpolate(coarse, size=medium.shape[-2:], mode='nearest')
        fine = self.lateral[0](fine) + F.interpolate(medium, size=fine.shape[-2:], mode='nearest')
        return [head(x) for head, x in zip(self.heads, (fine, medium, coarse))]

    @staticmethod
    def _boxes(raw, stride):
        h, w = raw.shape[-2:]
        y, x = torch.meshgrid(torch.arange(h, dtype=raw.dtype, device=raw.device),
                              torch.arange(w, dtype=raw.dtype, device=raw.device), indexing='ij')
        grid = torch.stack((x, y))[None]
        center = (grid + .5 + raw[:, :2]) * stride
        # The scale reference is also used for choosing suitable cells during training.
        extent = raw[:, 2:4].clamp(-8., 8.).exp() * (4 * stride)
        return torch.cat((center, extent), dim=1).flatten(2)

    def forward(self, images):
        outputs = []
        for raw, stride in zip(self._levels(images), STRIDES):
            outputs.append(torch.cat((self._boxes(raw, stride), raw[:, 4:].sigmoid().flatten(2)), dim=1))
        return torch.cat(outputs, dim=2)


def _assignment(targets, shape, sizes, classes):
    """Reserve one unique cell per instance before giving nearby cells additional supervision."""
    height, width = shape
    levels = []
    count = 0
    for (h, w), stride in zip(sizes, STRIDES):
        levels.append((h, w, stride, count))
        count += h*w
    target_tensor = torch.as_tensor(targets)
    if target_tensor.ndim != 2 or target_tensor.shape[1] != 5:
        raise ValueError('Detection labels must have shape [N,5] with class ID, center X/Y, width and height.')
    if len(target_tensor) > count:
        raise ValueError(f'{len(target_tensor)} objects exceed the {count} prediction cells. Use a larger training image.')
    rows = target_tensor.detach().cpu().tolist()
    boxes, candidates = [], []
    for label, x, y, w, h in rows:
        if (not all(math.isfinite(v) for v in (label,x,y,w,h)) or int(label) != label
                or not 0 <= label < classes or not (0 <= x <= 1 and 0 <= y <= 1 and 0 < w <= 1 and 0 < h <= 1)):
            raise ValueError('Invalid class ID or normalized detection coordinates.')
        cx, cy, bw, bh = x*width, y*height, w*width, h*height
        boxes.append((int(label), cx, cy, bw, bh))
        reference = math.sqrt(bw*bh)
        choices = []
        for level, (gh,gw,stride,offset) in enumerate(levels):
            gx, gy = cx/stride-.5, cy/stride-.5
            nearest_x, nearest_y = math.floor(gx+.5), math.floor(gy+.5)
            scale_penalty = 1.5 * abs(math.log2(reference/(4*stride)))
            for sy in range(max(0,nearest_y-1), min(gh,nearest_y+2)):
                for sx in range(max(0,nearest_x-1), min(gw,nearest_x+2)):
                    dx, dy = abs(sx-gx), abs(sy-gy)
                    cost = dx*dx+dy*dy + scale_penalty
                    inside = dx*stride <= bw/2 and dy*stride <= bh/2
                    choices.append((cost, offset+sy*gw+sx, level, inside))
        candidates.append(sorted(choices))
    used, result, extra = set(), [], []
    for target in sorted(range(len(rows)), key=lambda i: (boxes[i][3]*boxes[i][4], boxes[i])):
        choices = candidates[target]
        best = next((item for item in choices if item[1] not in used), None)
        if best is None:
            # Even fully coincident instances can use a different cell. Center offsets are unrestricted.
            _, cx, cy, bw, bh = boxes[target]
            for level, (gh,gw,stride,offset) in enumerate(levels):
                gx, gy = cx/stride-.5, cy/stride-.5
                penalty = 1.5 * abs(math.log2(math.sqrt(bw*bh)/(4*stride)))
                for sy in range(gh):
                    for sx in range(gw):
                        cell = offset+sy*gw+sx
                        if cell in used:
                            continue
                        proposal = ((sx-gx)**2+(sy-gy)**2+penalty, cell, level, False)
                        if best is None or proposal < best:
                            best = proposal
        _, cell, level, _ = best
        used.add(cell)
        result.append((cell, STRIDES[level], boxes[target]))
        for cost, site, other_level, inside in choices:
            if site != cell and other_level == level and inside:
                extra.append((cost, site, target, level))
    extras_per_target = [0] * len(rows)
    for _, site, target, level in sorted(extra):
        if site not in used and extras_per_target[target] < 2:
            used.add(site)
            extras_per_target[target] += 1
            result.append((site, STRIDES[level], boxes[target]))
    return result


def _giou(pred, target):
    p0, p1 = pred[:, :2] - pred[:, 2:]/2, pred[:, :2] + pred[:, 2:]/2
    t0, t1 = target[:, :2] - target[:, 2:]/2, target[:, :2] + target[:, 2:]/2
    intersection = (torch.minimum(p1,t1)-torch.maximum(p0,t0)).clamp_min(0).prod(dim=1)
    union = (pred[:, 2:].prod(dim=1)+target[:, 2:].prod(dim=1)-intersection).clamp_min(1e-8)
    enclosure = (torch.maximum(p1,t1)-torch.minimum(p0,t0)).prod(dim=1).clamp_min(1e-8)
    return intersection/union - (enclosure-union)/enclosure


def detection_loss(model, images, targets):
    """Focal classification and aligned center/size/GIoU regression on assigned grid cells."""
    if images.ndim != 4 or images.shape[1] != 3 or len(targets) != len(images) or not len(targets):
        raise ValueError('Expected RGB training images and one target tensor per image.')
    levels = model._levels(images)
    sizes = [raw.shape[-2:] for raw in levels]
    logits = torch.cat([raw[:, 4:].flatten(2) for raw in levels], dim=2).transpose(1,2).float()
    labels = torch.zeros_like(logits)
    batch_ids, cells, strides, class_ids, expected = [], [], [], [], []
    for i, target in enumerate(targets):
        for cell, stride, (label, cx, cy, w, h) in _assignment(target, images.shape[-2:], sizes, model.num_classes):
            batch_ids.append(i)
            cells.append(cell)
            strides.append(stride)
            class_ids.append(label)
            expected.append((cx, cy, w, h))
    regression = logits.new_zeros(())
    if cells:
        indices = torch.tensor([batch_ids, cells, class_ids], device=logits.device, dtype=torch.long)
        batch_idx, cell_idx, cls_idx = indices.unbind()
        labels[batch_idx, cell_idx, cls_idx] = 1.
        decoded = torch.cat([model._boxes(raw.float(), stride) for raw, stride in zip(levels, STRIDES)], dim=2)
        pred = decoded.transpose(1,2)[batch_idx, cell_idx]
        actual = logits.new_tensor(expected)
        scale = logits.new_tensor(strides)[:, None]
        center_loss = F.smooth_l1_loss(pred[:, :2]/scale, actual[:, :2]/scale)
        size_loss = F.smooth_l1_loss(pred[:, 2:].log(), actual[:, 2:].clamp_min(1e-8).log())
        regression = 2*(1-_giou(pred,actual)).mean() + center_loss + size_loss
    error = F.binary_cross_entropy_with_logits(logits, labels, reduction='none')
    # -expm1(-BCE) is 1-p for the true class and p for the background.
    focal = (error * (-torch.expm1(-error)).square() * (.75-.5*labels)).sum() / max(1, len(cells))
    return focal + regression


def export_onnx(model, path, class_names, image_size, dynamic=False):
    """Export a self-contained float32 model and atomically replace the destination after validation."""
    import onnx
    if isinstance(class_names, dict):
        class_names = [class_names[i] if i in class_names else class_names[str(i)] for i in range(len(class_names))]
    names = list(class_names)
    if (len(names) != model.num_classes or any(not isinstance(s,str) or not s.strip() or len(s)>128
            or any(unicodedata.category(c).startswith('C') for c in s) for s in names)):
        raise ValueError('Supply one valid class name, up to 128 characters, per detector class.')
    metadata = json.dumps(dict(enumerate(names)), ensure_ascii=False, separators=(',', ':'))
    if len(metadata.encode('utf-8')) > 65536:
        raise ValueError('Class metadata exceeds the supported 64 KiB limit.')
    height, width = (image_size, image_size) if isinstance(image_size, int) else image_size
    if any(type(value) is not int or value < 1 for value in (height,width)):
        raise ValueError('The detector image dimensions must be positive integers.')
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Export on a copy so validation cannot change the caller's batch-normalization state or device.
    network = copy.deepcopy(model).cpu().float().eval()
    axes = {'images': {0:'batch',2:'height',3:'width'}, 'detections': {0:'batch',2:'cells'}} if dynamic else None
    with tempfile.TemporaryDirectory(prefix='.vl-detector-', dir=dest.parent) as temp:
        staged = Path(temp)/'detector.onnx'
        with torch.no_grad():
            torch.onnx.export(network, torch.zeros(1,3,height,width), str(staged), opset_version=17,
                              input_names=['images'], output_names=['detections'], dynamic_axes=axes, dynamo=False)
        graph = onnx.load(str(staged))
        onnx.helper.set_model_props(graph, {'names':metadata, 'coordinate_units':'pixels', 'end2end':'false',
                                            'architecture':ARCHITECTURE})
        # The channel count is static even when reshape tracing infers a symbolic output dimension.
        graph.graph.output[0].type.tensor_type.shape.dim[1].dim_value = 4+model.num_classes
        onnx.checker.check_model(graph)
        onnx.save(graph, str(staged))
        os.replace(staged, dest)
    return dest
