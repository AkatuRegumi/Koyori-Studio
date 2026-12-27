from __future__ import annotations

"""Disposable Mask gestures/overlays attached to AnnotationCanvas.

No video reader, Dataset or evidence authority lives here. One bounded editable
image and a bounded presentation LRU serve the existing verified Replay frame.
"""

from collections import OrderedDict
import math
import time

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPathItem

from automation_studio.gameplay_spatial_mask import SpatialTeachingMask

MASK_TOOLS = ("free_lasso","polygon_lasso","brush","eraser")
MAX_GESTURE_POINTS = 4096
MARKED_COLOR, INFERRED_COLOR = QColor(255,160,70,128),QColor(150,100,240,128)


def image_from_labels(labels):
    h,w = labels.shape
    image = QImage(w,h,QImage.Format_ARGB32_Premultiplied); image.fill(Qt.transparent)
    # Native Qt premultiplied pixels, independent of host byte order.
    pixels = np.frombuffer(image.bits(),np.uint32).reshape(h,image.bytesPerLine()//4)[:,:w]
    for label,color in ((1,MARKED_COLOR),(2,INFERRED_COLOR)):
        a = color.alpha()
        pixels[labels == label] = (a<<24)|((color.red()*a//255)<<16)|((color.green()*a//255)<<8)|(color.blue()*a//255)
    return image


def labels_from_image(image):
    pixels = np.frombuffer(image.bits(),np.uint32).reshape(image.height(),image.bytesPerLine()//4)[:,:image.width()]
    red,alpha = (pixels>>16)&255,pixels>>24
    # Both flat colors use alpha=128. Antialiasing is deliberately disabled;
    # semi-covered pixels never invent another evidence category.
    labels = np.zeros((image.height(),image.width()),np.uint8)
    labels[(alpha != 0)&(red >= 110)] = 1
    labels[(alpha != 0)&(red < 110)] = 2
    return labels


class MaskImageItem(QGraphicsItem):
    def __init__(self,image,x=0,y=0):
        super().__init__(); self.image = image; self.setPos(x,y)
        self.setFlag(QGraphicsItem.ItemUsesExtendedStyleOption)
        self.setAcceptedMouseButtons(Qt.NoButton)

    def boundingRect(self): return QRectF(0,0,self.image.width(),self.image.height())

    def paint(self,painter,option,widget=None):
        area = option.exposedRect.intersected(self.boundingRect())
        painter.drawImage(area,self.image,area)


class MaskOverlayCache:
    def __init__(self,budget_bytes=32*1024*1024):
        self.budget_bytes = budget_bytes; self.bytes = self.peak_bytes = self.hits = self.decodes = self.evictions = 0
        self._images = OrderedDict(); self._source = None

    def clear(self): self._images.clear(); self.bytes = 0; self._source = None

    def for_source(self,source):
        if self._source != source: self.clear(); self._source = source

    def image(self,mask,scope):
        if mask.bounds is None: return None
        key = (scope,mask.sha256)
        if key in self._images:
            self.hits += 1; self._images.move_to_end(key); return self._images[key]
        b = mask.bounds; labels = mask.labels(); self.decodes += 1
        image = image_from_labels(labels[int(b.y):int(b.y+b.height),int(b.x):int(b.x+b.width)])
        size = image.sizeInBytes()
        while self._images and self.bytes+size > self.budget_bytes:
            _,prior = self._images.popitem(last=False); self.bytes -= prior.sizeInBytes(); self.evictions += 1
        if size <= self.budget_bytes:
            self._images[key] = image; self.bytes += size; self.peak_bytes = max(self.peak_bytes,self.bytes)
        return image


class MaskGestureEditor:
    def __init__(self,canvas):
        self.canvas = canvas; self.config = None; self.tool = None
        self.image = self.item = self.path_item = self.token = None
        self.points = []; self._hidden = []; self.last = None
        self.operations = 0; self.paint_ms = []; self.max_working_bytes = 0

    def configure(self,tool=None,diameter=30,layer=1,begin=None,commit=None,error=None):
        config = (tool,diameter,layer,begin,commit,error)
        if config != self.config: self.cancel()
        self.config = config; self.tool = tool if tool in MASK_TOOLS else None
        self.diameter = max(1,min(256,int(diameter))); self.layer = layer
        self.begin,self.commit,self.error = begin,commit,error

    def cancel(self):
        for item in (self.item,self.path_item):
            if item is not None and item.scene() is not None: item.scene().removeItem(item)
        for item in self._hidden:
            if item.scene() is not None: item.setVisible(True)
        self.image = self.item = self.path_item = self.token = None
        self.points = []; self._hidden = []; self.last = None

    def _point(self,event):
        p = self.canvas.mapToScene(event.position().toPoint())
        if not math.isfinite(p.x()) or not math.isfinite(p.y()) or max(abs(p.x()),abs(p.y())) > 32768:
            raise ValueError("画面坐标超出有界编辑范围")
        return p

    def _start(self):
        if self.image is not None: return True
        if not self.begin: return False
        result = self.begin()
        if result is None: return False
        self.token,labels,tag = result
        self.image = image_from_labels(labels)
        self.max_working_bytes = max(self.max_working_bytes,self.image.sizeInBytes())
        self._hidden = [i for i in self.canvas.scene().items() if i.data(0) == tag or i.data(1) == tag]
        for i in self._hidden: i.setVisible(False)
        self.item = MaskImageItem(self.image); self.item.setZValue(12); self.canvas.scene().addItem(self.item)
        return True

    def _stroke(self,first,last):
        started = time.perf_counter(); painter = QPainter(self.image)
        painter.setRenderHint(QPainter.Antialiasing,False)
        painter.setCompositionMode(QPainter.CompositionMode_Clear if self.tool == "eraser" else QPainter.CompositionMode_Source)
        color = MARKED_COLOR if self.layer == 1 else INFERRED_COLOR
        painter.setPen(QPen(color,self.diameter,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
        painter.drawLine(first,last); painter.end()
        area = QRectF(first,last).normalized().adjusted(-self.diameter,-self.diameter,self.diameter,self.diameter)
        self.item.update(area); self.operations += 1
        self.paint_ms.append((time.perf_counter()-started)*1000)
        if len(self.paint_ms) > 512: del self.paint_ms[:256]

    def _preview(self):
        if self.path_item is None:
            self.path_item = QGraphicsPathItem(); self.path_item.setZValue(13)
            pen = QPen(QColor("#ffffff"), 1, Qt.DashLine)
            pen.setCosmetic(True)
            self.path_item.setPen(pen); self.canvas.scene().addItem(self.path_item)
        path = QPainterPath(self.points[0])
        for p in self.points[1:]: path.lineTo(p)
        self.path_item.setPath(path)

    def _finish(self):
        if self.image is None: return
        try:
            if self.tool in ("free_lasso","polygon_lasso"):
                if len(self.points) < 3: self.cancel(); return
                path = QPainterPath(self.points[0])
                for p in self.points[1:]: path.lineTo(p)
                path.closeSubpath(); path.setFillRule(Qt.OddEvenFill)
                painter = QPainter(self.image); painter.setRenderHint(QPainter.Antialiasing,False)
                painter.setCompositionMode(QPainter.CompositionMode_Source)
                painter.fillPath(path,MARKED_COLOR if self.layer == 1 else INFERRED_COLOR); painter.end()
            mask = SpatialTeachingMask.from_labels(labels_from_image(self.image))
            token,commit = self.token,self.commit
            self.cancel()
            commit(token,mask)
        except Exception as exc:
            self.cancel()
            if self.error: self.error(str(exc))

    def mouse_press(self,event):
        if not self.tool or event.button() != Qt.LeftButton: return False
        try:
            if not self._start(): return True
            p = self._point(event)
            if self.tool == "polygon_lasso":
                if len(self.points) >= MAX_GESTURE_POINTS: raise ValueError("套索顶点达到预算，请完成或取消")
                self.points.append(p); self._preview()
            else:
                self.last = p; self.points = [p]
                if self.tool in ("brush","eraser"): self._stroke(p,p)
        except Exception as exc:
            self.cancel()
            if self.error: self.error(str(exc))
        return True

    def mouse_move(self,event):
        if self.image is None or self.tool == "polygon_lasso": return False
        try:
            p = self._point(event)
            if self.tool in ("brush","eraser"): self._stroke(self.last,p)
            else:
                if len(self.points) >= MAX_GESTURE_POINTS: raise ValueError("自由套索达到顶点预算，请完成较小区段")
                self.points.append(p); self._preview()
            self.last = p
        except Exception as exc:
            self.cancel()
            if self.error: self.error(str(exc))
        return True

    def mouse_release(self,event):
        if self.image is None or event.button() != Qt.LeftButton: return False
        if self.tool != "polygon_lasso":
            self.mouse_move(event); self._finish()
        return True

    def mouse_double_click(self,event):
        if self.tool != "polygon_lasso" or self.image is None: return False
        self._finish(); return True

    def key_press(self,event):
        if self.image is None: return False
        if event.key() == Qt.Key_Escape: self.cancel(); return True
        if self.tool == "polygon_lasso" and event.key() in (Qt.Key_Return,Qt.Key_Enter): self._finish(); return True
        if self.tool == "polygon_lasso" and event.key() == Qt.Key_Backspace:
            if self.points: self.points.pop()
            if self.points: self._preview()
            else: self.cancel()
            return True
        return False
