"""Bounded offline SAM2 experiment, never a product model/Observer registration.

Preparation uses the original Replay/Teaching owners. An isolated Python worker
runs the official predictor with one box at local frame zero, CPU offloading,
forward-only propagation and the existing Resident Health admission. Masks have
no SceneState, identity, footpoint, input or training-truth authority.
"""
import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time


CONFIG = "configs/sam2.1/sam2.1_hiera_t.yaml"
MAX_FRAMES = 60
MAX_INPUT_BYTES = 64 * 1024**2
LONG_MAX_FRAMES = 150
LONG_MAX_INPUT_BYTES = 256 * 1024**2
MAX_HOST_RSS_BYTES = 6 * 1024**3


# Shared implementation; the harness adds comparisons/reports, not another producer.
from automation_studio.gameplay_spatial_teaching import (
    experiment_limits, digest, write_json, prepare_window, validate_prepared, health_guard, check_compute_exclusivity, collect_masks, worker, analyse_masks, run_window, stop_worker
)


def review_sheet(windows, selected_frames, output, *, follow_mask=False):
    """At most 12 source frames, with full context and a fixed per-window crop."""
    import numpy as np
    from PIL import Image, ImageDraw
    selected=sorted(set(selected_frames))
    if not 1 <= len(selected) <= 12: raise ValueError("A2_REVIEW_FRAME_BUDGET")
    cells=[]
    for directory,reference in windows:
        directory,reference=Path(directory),Path(reference)
        result=json.loads((directory/'A2.analysed.json').read_text(encoding='utf-8'))
        source=json.loads((directory/'window.json').read_text(encoding='utf-8'))
        comparisons=[json.loads((reference/f'{name}.baseline.json').read_text(encoding='utf-8')) for name in ('A0','A1')]
        predictions=[{p['frame_id']:p['region'] for p in data['proposals']} for data in comparisons]
        s=source['prompt_bbox_xyxy'];cx=(s[0]+s[2])/2;cy=(s[1]+s[3])/2
        crop=(int(cx-240),int(cy-220),int(cx+240),int(cy+260))
        for row in result['records']:
            if row['frame_one_based'] not in selected: continue
            frame=Image.open(directory/'input'/row['jpeg']).convert('RGB')
            mask=np.asarray(Image.open(directory/row['mask']))>0
            pixels=np.asarray(frame).copy();pixels[mask]=(pixels[mask]*.55+np.array([255,40,190])*.45).astype(np.uint8)
            frame=Image.fromarray(pixels);draw=ImageDraw.Draw(frame)
            for positions,color in zip(predictions,('#66ff66','#ffaa33')):
                b=positions.get(row['frame_id'],source['seed']['region'] if row['local_index']==0 else None)
                if b:draw.rectangle((b['x'],b['y'],b['x']+b['width'],b['y']+b['height']),outline=color,width=2)
            if row['bbox_xyxy']:draw.rectangle(row['bbox_xyxy'],outline='#00ffff',width=2)
            view=crop
            if follow_mask and row['bbox_xyxy']:
                b=row['bbox_xyxy'];x=max(0,min(frame.width-480,int((b[0]+b[2])/2-240)))
                y=max(0,min(frame.height-480,int((b[1]+b[3])/2-240)))
                view=(x,y,x+480,y+480)
            panel=Image.new('RGB',(900,520),'#202020');context=frame.copy();context.thumbnail((400,300))
            panel.paste(context,(0,90));panel.paste(frame.crop(view),(410,38))
            caption=f"Frame {row['frame_one_based']} | PTS {row['pts_us']} us | IDENTITY UNKNOWN"
            ImageDraw.Draw(panel).text((8,5),caption,fill='white')
            ImageDraw.Draw(panel).text((8,27),'A0 green | A1 orange | A2 cyan bbox / magenta mask',fill='white')
            ImageDraw.Draw(panel).text((8,400),'Flags: '+','.join(row.get('diagnostic_flags',[])),fill='white')
            if follow_mask:ImageDraw.Draw(panel).text((8,425),'Crop follows candidate; not identity proof',fill='white')
            cells.append((row['frame_one_based'],panel))
    if sorted(n for n,p in cells)!=selected:raise ValueError('A2_REVIEW_SOURCE_FRAME_MISSING_OR_DUPLICATE')
    sheet=Image.new('RGB',(1800,520*math.ceil(len(cells)/2)),'#202020')
    for i,(number,panel) in enumerate(sorted(cells,key=lambda c:c[0])):sheet.paste(panel,((i%2)*900,(i//2)*520))
    sheet.save(output,quality=92)
    return str(output)


from automation_studio.reviewed_mask_assets import export_mask_candidates


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--worker");group.add_argument("--export-mask-candidates")
    parser.add_argument("--assets");parser.add_argument("--output");parser.add_argument("--maximum",type=int,default=12)
    args=parser.parse_args()
    if args.export_mask_candidates:
        if not args.output:parser.error('--output required for export')
        result=export_mask_candidates(args.export_mask_candidates,args.output,maximum=args.maximum)
        print(json.dumps({'candidates':len(result['candidates']),'status':'UNREVIEWED','output':args.output}));return
    if not args.assets:parser.error('--assets required for worker')
    try:worker(args.worker,args.assets)
    except Exception as exc:
        write_json(Path(args.worker)/"A2.error.json",{"type":type(exc).__name__,"reason":str(exc)})
        raise


if __name__=="__main__":main()
