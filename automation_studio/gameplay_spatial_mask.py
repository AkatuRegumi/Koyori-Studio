from __future__ import annotations

"""Bounded screen-pixel teaching coverage, not detector labels or safe space.

Two disjoint bit planes distinguish direct human marks from inference. Zero,
erasure, occlusion and everything outside the image remain UNKNOWN. Compression
and hashes provide integrity only; Dataset/Frame/PTS authority stays in Store.
"""

import base64
import binascii
from dataclasses import dataclass
import hashlib
import zlib

import numpy as np

from automation_studio.training_dataset_project import BoundingBox, TrainingDatasetProjectError

MAX_MASK_PIXELS = 16 * 1024 * 1024
MAX_MASK_SIDE = 8192
MAX_MASK_COMPRESSED_BYTES = 2 * 1024 * 1024
MAX_MECHANIC_MASK_BYTES = 16 * 1024 * 1024
MAX_DOCUMENT_MASK_BYTES = 64 * 1024 * 1024
MASK_ENCODING = "zlib_bitplanes_v1"
_POPCOUNT = np.array([i.bit_count() for i in range(256)], dtype=np.uint8)


def _require(ok, code):
    if not ok: raise TrainingDatasetProjectError("GAMEPLAY_MASK_" + code)


@dataclass(frozen=True)
class SpatialTeachingMask:
    width: int
    height: int
    payload: str
    sha256: str

    def __post_init__(self):
        _require(type(self.width) is int and type(self.height) is int and
            1 <= self.width <= MAX_MASK_SIDE and 1 <= self.height <= MAX_MASK_SIDE and
            self.width * self.height <= MAX_MASK_PIXELS, "DIMENSIONS_INVALID")
        _require(isinstance(self.payload,str) and len(self.payload) <= 4*((MAX_MASK_COMPRESSED_BYTES+2)//3), "PAYLOAD_BUDGET")
        raw, compressed = self._unpack()
        _require(isinstance(self.sha256,str) and self.sha256 == "sha256:"+hashlib.sha256(raw).hexdigest(), "HASH_MISMATCH")
        n = self.width*self.height; size = (n+7)//8
        marked, inferred = np.frombuffer(raw[:size],np.uint8),np.frombuffer(raw[size:],np.uint8)
        _require(not np.any(marked & inferred), "OVERLAPPING_PLANES")
        if n % 8: _require(not ((int(marked[-1])|int(inferred[-1])) & ((1 << (8-n%8))-1)), "PADDING_INVALID")
        counts = int(_POPCOUNT[marked].sum()),int(_POPCOUNT[inferred].sum())
        bounds = None
        if sum(counts):
            union = np.unpackbits(marked|inferred,count=n).reshape(self.height,self.width)
            xs,ys = np.flatnonzero(union.any(axis=0)),np.flatnonzero(union.any(axis=1))
            bounds = (int(xs[0]),int(ys[0]),int(xs[-1]-xs[0]+1),int(ys[-1]-ys[0]+1))
        # Retain only tiny verified summaries, never all decoded masks.
        object.__setattr__(self,"_summary",(counts,bounds,len(compressed)))

    def _unpack(self):
        try: compressed = base64.b64decode(self.payload,validate=True)
        except (binascii.Error,ValueError): raise TrainingDatasetProjectError("GAMEPLAY_MASK_BASE64_INVALID") from None
        _require(0 < len(compressed) <= MAX_MASK_COMPRESSED_BYTES, "PAYLOAD_BUDGET")
        expected = 2*((self.width*self.height+7)//8)
        try:
            decoder = zlib.decompressobj()
            raw = decoder.decompress(compressed,expected+1)
        except zlib.error: raise TrainingDatasetProjectError("GAMEPLAY_MASK_COMPRESSION_INVALID") from None
        _require(len(raw) == expected and decoder.eof and not decoder.unconsumed_tail and not decoder.unused_data,
            "DECOMPRESSED_SIZE_INVALID")
        return raw,compressed

    def to_dict(self):
        return {"encoding":MASK_ENCODING,"width":self.width,"height":self.height,"payload":self.payload,
            "sha256":self.sha256,"coverage":"visible_pixels_only","unmarked":"UNKNOWN","outside":"UNKNOWN"}

    @classmethod
    def from_dict(cls,data):
        _require(isinstance(data,dict) and set(data) == {"encoding","width","height","payload","sha256","coverage","unmarked","outside"},
            "FIELDS_INVALID")
        _require(data["encoding"] == MASK_ENCODING and data["coverage"] == "visible_pixels_only" and
            data["unmarked"] == data["outside"] == "UNKNOWN", "COVERAGE_INVALID")
        return cls(data["width"],data["height"],data["payload"],data["sha256"])

    @classmethod
    def from_labels(cls,labels):
        array = np.asarray(labels)
        _require(array.ndim == 2 and array.dtype == np.uint8, "LABELS_INVALID")
        height,width = array.shape
        _require(1 <= width <= MAX_MASK_SIDE and 1 <= height <= MAX_MASK_SIDE and width*height <= MAX_MASK_PIXELS,
            "DIMENSIONS_INVALID")
        _require(not np.any(array > 2), "LABELS_INVALID")
        raw = np.packbits(array == 1).tobytes()+np.packbits(array == 2).tobytes()
        compressed = zlib.compress(raw,6)
        _require(len(compressed) <= MAX_MASK_COMPRESSED_BYTES, "PAYLOAD_BUDGET")
        return cls(width,height,base64.b64encode(compressed).decode("ascii"),"sha256:"+hashlib.sha256(raw).hexdigest())

    def labels(self):
        raw,_ = self._unpack(); n = self.width*self.height; size = (n+7)//8
        marked = np.unpackbits(np.frombuffer(raw[:size],np.uint8),count=n)
        inferred = np.unpackbits(np.frombuffer(raw[size:],np.uint8),count=n)
        return (marked+2*inferred).reshape(self.height,self.width)

    @property
    def bounds(self):
        return BoundingBox(*self._summary[1]) if self._summary[1] else None

    @property
    def compressed_bytes(self): return self._summary[2]

    def summary(self):
        marked,inferred = self._summary[0]
        return {"marked_pixels":marked,"inferred_pixels":inferred,"unknown_pixels":self.width*self.height-marked-inferred,
            "compressed_bytes":self.compressed_bytes,"outside":"UNKNOWN"}


def sample_mask_labels(sample,width,height):
    """Explicit conversion of an existing inspected vector to editable pixels.

    This is not an extrapolation of a partial ellipse. Only the original shape
    inside its saved bounds is rasterized; all other pixels stay unknown.
    """
    _require(type(width) is int and type(height) is int and 1 <= width <= MAX_MASK_SIDE and
        1 <= height <= MAX_MASK_SIDE and width*height <= MAX_MASK_PIXELS, "DIMENSIONS_INVALID")
    if sample is None: return np.zeros((height,width),np.uint8)
    if sample.mask is not None:
        _require((sample.mask.width,sample.mask.height) == (width,height), "FRAME_DIMENSIONS_MISMATCH")
        return sample.mask.labels()
    labels = np.zeros((height,width),np.uint8)
    b = sample.region
    if b is None: return labels
    left,top = max(0,int(np.floor(b.x))),max(0,int(np.floor(b.y)))
    right,bottom = min(width,int(np.ceil(b.x+b.width))),min(height,int(np.ceil(b.y+b.height)))
    y,x = np.ogrid[top:bottom,left:right]
    inside = ((x+.5-b.x-b.width/2)/(b.width/2))**2+((y+.5-b.y-b.height/2)/(b.height/2))**2 <= 1 if sample.shape == "ellipse" else \
        ((x+.5 >= b.x)&(x+.5 < b.x+b.width)&(y+.5 >= b.y)&(y+.5 < b.y+b.height))
    labels[top:bottom,left:right][inside] = 2 if sample.record_id and sample.review != "human_reviewed" else 1
    return labels


def check_mask_payload_budget(objects,maximum):
    """Fail before inflating many individually valid compressed samples."""
    encoded = 0
    for obj in objects:
        if not isinstance(obj,dict) or not isinstance(obj.get("samples"),list): continue
        for sample in obj["samples"]:
            mask = sample.get("mask") if isinstance(sample,dict) else None
            payload = mask.get("payload") if isinstance(mask,dict) else None
            if isinstance(payload,str): encoded += len(payload)
    _require(encoded <= 4*((maximum+2)//3), "TOTAL_PAYLOAD_BUDGET")
