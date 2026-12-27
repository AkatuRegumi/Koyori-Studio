"""Existing OCR engine parameter, raw outputs and optional real-image replay."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from automation_studio.runtime_adapters.ocr_backend_registry import RapidOCROnnxAdapter,OCRImageFrame
from automation_studio.runtime_plan.ocr_runtime import OCRBackendRequest

REGRESSION_META={"tiers": ("focused",), "area": "ocr_detection_margin", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def request(params):
    return OCRBackendRequest(node_id='replay',backend_id='rapidocr',languages=('eng',),
        region={},capture_source={},match_mode='non_empty',expected_text='',
        case_sensitive=True,min_confidence=.5,max_chars=4096,params=params)


def test_existing_margin_parameter_is_explicit_per_call_and_never_rewrites_text():
    calls=[]
    class Engine:
        def __call__(self,image,*,unclip_ratio):
            calls.append(unclip_ratio)
            return SimpleNamespace(boxes=np.array([[[0,0],[10,0],[10,10],[0,10]]]),txts=('raw|text',),scores=(.83144,))
    adapter=RapidOCROnnxAdapter();adapter._engine=Engine();adapter._engine_type='rapidocr'
    ok,png=cv2.imencode('.png',np.zeros((16,32,3),dtype=np.uint8));assert ok
    frame=OCRImageFrame(png.tobytes(),32,16)
    for params in ({},{'unclip_ratio':1.6},{}):
        r=adapter.recognize(frame,request(params))
        assert r.ok and r.text=='raw|text' and r.confidence==.83144
        assert r.raw['unclip_ratio']==calls[-1]
    assert calls==[1.2,1.6,1.2]


@pytest.mark.skipif(not os.environ.get('KOYORI_OCR_REPLAY_DIR'),reason='Explicit private WGC replay assets required; never captures or downloads models')
def test_real_captured_caret_pair_and_independent_text_scenes(tmp_path):
    root=Path(os.environ['KOYORI_OCR_REPLAY_DIR'])
    adapter=RapidOCROnnxAdapter();assert adapter.prepare(width=1024,height=512)[0]
    rows=[]
    for name,file in [('caret','caret-visible-pair.png'),('clear','wgc-paired-visual.png')]:
        img=cv2.imread(str(root/file))[80:592,16:1040]
        ok,png=cv2.imencode('.png',img);assert ok
        frame=OCRImageFrame(png.tobytes(),1024,512)
        old=adapter.recognize(frame,request({'unclip_ratio':1.6}))
        new=adapter.recognize(frame,request({}))
        assert old.text==('135g ' if name=='caret' else '1359')
        assert new.text=='1359' and new.confidence>.95
        rows.append({'scene':name,'old_text':old.text,'old_confidence':old.confidence,
            'new_text':new.text,'new_confidence':new.confidence,'margin':new.raw['unclip_ratio']})
    for name in ('50729','STATUS'):
        p=root/f'offline-{name}-caret-False.png'
        r=adapter.recognize(OCRImageFrame(p.read_bytes(),640,160),request({}))
        assert r.ok and r.text==name
        rows.append({'scene':name,'text':r.text,'confidence':r.confidence})
    # A counterexample remains raw model output; never repair a glyph/vertical
    # stroke using the expected target. This test grants no effect verdict.
    p=root/'offline-50729-caret-True.png'
    r=adapter.recognize(OCRImageFrame(p.read_bytes(),640,160),request({}))
    rows.append({'scene':'remaining-caret-counterexample','text':r.text,'confidence':r.confidence,'effect':'NOT_EVALUATED'})
    (tmp_path/'real-ocr-replay.json').write_text(json.dumps(rows,indent=2),encoding='utf8')
