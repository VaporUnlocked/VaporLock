"""Native-resolution fluid vapor, using only the Qt runtime already shipped.

The fragment shader evaluates the supplied design's two moving UV fields at
every framebuffer pixel. A textured triangle mesh is the native-pixel software
fallback; neither path stretches a pre-rendered animation frame.
"""
from __future__ import annotations

from functools import lru_cache
import math
from pathlib import Path
from time import perf_counter

from PySide6.QtCore import QObject, QPointF, QRectF, QRunnable, Qt, Signal
from PySide6.QtGui import (QColor,QImage,QOffscreenSurface,QOpenGLContext,QPainter,
                          QPainterPath,QSurfaceFormat,QTransform)
from PySide6.QtOpenGL import (QOpenGLFramebufferObject,QOpenGLShader,QOpenGLShaderProgram,
                             QOpenGLTexture,QOpenGLTimerQuery,QOpenGLVertexArrayObject)
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QApplication

BASE_COLOR = '#040d1f'
REFERENCE_WIDTH, REFERENCE_HEIGHT = 864., 510.

VERTEX_SHADER = '''#version 330 core
void main() {
    vec2 position = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2));
    gl_Position = vec4(position * 2.0 - 1.0, 0.0, 1.0);
}
'''
FRAGMENT_SHADER = '''#version 330 core
uniform sampler2D vaporSource;
uniform vec2 viewport;
uniform float phase;
uniform float intensity;
out vec4 fragment;
float smoke(vec2 p) {
    vec2 uv = p / vec2(1024.0, 576.0);
    if (any(lessThan(uv, vec2(0.0))) || any(greaterThanEqual(uv, vec2(1.0))))
        return 0.0;
    return texture(vaporSource, uv).b * 255.0;
}
void main() {
    // The design mirrors the entire atmosphere, while image Y runs downward.
    vec2 p = (vec2(1.0) - gl_FragCoord.xy / viewport) * vec2(864.0, 510.0);
    float x=p.x, y=p.y, t=phase;
    float sx=44.0*sin(.31*t), sy=65.0*cos(.2*t);
    float a=sin(x*.012+y*.009+t*.39);
    float b=cos(y*.022-x*.007+t*.33);
    vec2 first=vec2(x*.95+y*.33+25.0+sx+23.0*b+14.0*sin(a*2.4+x*.019-t*.54),
                    y*.88-x*.34+181.0+sy+35.0*a+13.0*sin(2.0*b+y*.03+t*.64));
    vec2 second=vec2(872.0-x*.81+y*.21-sy+21.0*sin(y*.02+t*.42+x*.012),
                     585.0-y*.9-x*.3+sx+31.0*b+12.0*cos(a*2.0-y*.017+t*.3));
    float A=smoke(first)*intensity, B=smoke(second)*intensity;
    fragment=vec4((vec3(4.0,13.0,31.0)+A*vec3(.24,.71,.94)+B*vec3(.11,.29,.92))/255.0,1.0);
}
'''


def fluid_coordinates(x, y, phase):
    """The original time-varying fields, shared by software and shader checks."""
    sx, sy = 44*math.sin(.31*phase), 65*math.cos(.2*phase)
    a = math.sin(x*.012+y*.009+phase*.39)
    b = math.cos(y*.022-x*.007+phase*.33)
    return ((x*.95+y*.33+25+sx+23*b+14*math.sin(a*2.4+x*.019-phase*.54),
             y*.88-x*.34+181+sy+35*a+13*math.sin(2*b+y*.03+phase*.64)),
            (872-x*.81+y*.21-sy+21*math.sin(y*.02+phase*.42+x*.012),
             585-y*.9-x*.3+sx+31*b+12*math.cos(a*2-y*.017+phase*.3)))


@lru_cache(maxsize=2)
def source_image(filename):
    image = QImage(str(filename))
    if image.isNull():
        raise RuntimeError('The bundled full-resolution vapor source is missing or unreadable')
    return image.convertToFormat(QImage.Format.Format_RGBA8888)


@lru_cache(maxsize=2)
def _software_layers(filename):
    source = source_image(filename)
    width, height = source.width(), source.height()
    blue = bytes(source.constBits())[2::4]
    layers = []
    for coefficients in ((.24,.71,.94),(.11,.29,.92)):
        pixels = bytearray(width*height*4)
        for channel, coefficient in enumerate(coefficients):
            pixels[channel::4] = blue.translate(bytes(round(value*coefficient) for value in range(256)))
        pixels[3::4] = b'\xff'*(width*height)
        layers.append(QImage(pixels,width,height,width*4,QImage.Format.Format_RGBA8888).copy())
    return tuple(layers)


def _triangle_transform(source, target):
    x0,y0=source[0]; x1,y1=source[1]; x2,y2=source[2]
    a0,b0=target[0]; a1,b1=target[1]; a2,b2=target[2]
    x1-=x0; y1-=y0; x2-=x0; y2-=y0
    a1-=a0; b1-=b0; a2-=a0; b2-=b0
    determinant=x1*y2-x2*y1
    if abs(determinant)<1.e-8:return None
    a=(a1*y2-a2*y1)/determinant; c=(x1*a2-x2*a1)/determinant
    b=(b1*y2-b2*y1)/determinant; d=(x1*b2-x2*b1)/determinant
    return QTransform(a,b,c,d,a0-a*x0-c*y0,b0-b*x0-d*y0)


def paint_software_vapor(painter, rect, filename, intensity=.73, phase=.4):
    """Deform the original texture into native output pixels without a cache."""
    area=QRectF(rect)
    painter.fillRect(area,QColor(BASE_COLOR))
    if intensity<=0 or area.isEmpty():return
    layers=_software_layers(str(filename))
    # Geometry interpolation is a fallback, not a reduced-resolution framebuffer.
    # Native texture detail survives at every destination pixel and every size.
    step=36
    xs=list(range(0,864,step))+[864]
    ys=list(range(0,510,step))+[510]
    points={}
    for y in ys:
        for x in xs:
            fields=fluid_coordinates(x,y,phase)
            points[x,y]=((area.left()+(1-x/864)*area.width(),area.top()+y/510*area.height()),
                         tuple((u*layers[0].width()/1024,v*layers[0].height()/576) for u,v in fields))
    painter.save()
    painter.setClipRect(area)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
    painter.setOpacity(max(0.,min(1.,intensity)))
    for layer,image in enumerate(layers):
        for iy in range(len(ys)-1):
            for ix in range(len(xs)-1):
                corners=[points[xs[ix],ys[iy]],points[xs[ix+1],ys[iy]],
                         points[xs[ix+1],ys[iy+1]],points[xs[ix],ys[iy+1]]]
                for indices in ((0,1,2),(0,2,3)):
                    target=[corners[index][0] for index in indices]
                    source=[corners[index][1][layer] for index in indices]
                    transform=_triangle_transform(source,target)
                    if transform is None:continue
                    clip=QPainterPath(QPointF(*target[0]))
                    clip.lineTo(QPointF(*target[1]));clip.lineTo(QPointF(*target[2]));clip.closeSubpath()
                    painter.save();painter.setClipPath(clip,Qt.ClipOperation.IntersectClip)
                    painter.setWorldTransform(transform,True)
                    painter.drawImage(QPointF(0,0),image)
                    painter.restore()
    painter.restore()


def software_frame(filename,width,height,intensity,phase):
    image=QImage(max(1,int(width)),max(1,int(height)),QImage.Format.Format_RGB32)
    painter=QPainter(image)
    paint_software_vapor(painter,image.rect(),filename,intensity,phase)
    painter.end()
    return image


class _FrameSignals(QObject):
    finished=Signal(object,object)


class SoftwareFrameWorker(QRunnable):
    """Only the compatibility renderer uses a worker; no image crosses the GPU."""
    def __init__(self,filename,key):
        super().__init__()
        self.filename,self.key=filename,key
        self.seconds=0.
        self.signals=_FrameSignals()

    def run(self):
        width,height,intensity,phase=self.key
        started=perf_counter()
        frame=software_frame(self.filename,width,height,intensity,phase)
        self.seconds=perf_counter()-started
        self.signals.finished.emit(self.key,frame)


def _surface_format():
    format=QSurfaceFormat()
    format.setVersion(3,3);format.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    format.setDepthBufferSize(0);format.setStencilBufferSize(0);format.setSamples(0)
    return format


def _create_resources(filename,parent=None):
    program=QOpenGLShaderProgram(parent)
    for kind,source in ((QOpenGLShader.ShaderTypeBit.Vertex,VERTEX_SHADER),
                        (QOpenGLShader.ShaderTypeBit.Fragment,FRAGMENT_SHADER)):
        if not program.addShaderFromSourceCode(kind,source):raise RuntimeError(program.log())
    if not program.link():raise RuntimeError(program.log())
    uniforms={name:program.uniformLocation(name) for name in ('vaporSource','viewport','phase','intensity')}
    texture=QOpenGLTexture(source_image(str(filename)))
    texture.setMinificationFilter(QOpenGLTexture.Filter.Linear)
    texture.setMagnificationFilter(QOpenGLTexture.Filter.Linear)
    texture.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)
    vao=QOpenGLVertexArrayObject(parent)
    if not vao.create():raise RuntimeError('A native vapor vertex array could not be created')
    return program,texture,vao,uniforms


def _draw(functions,program,texture,vao,uniforms,width,height,phase,intensity):
    functions.glViewport(0,0,width,height)
    functions.glDisable(0x0BE2)
    vao.bind();texture.bind(0);program.bind()
    # Explicit GL scalar types avoid PySide's int/float overload ambiguity.
    functions.glUniform1i(uniforms['vaporSource'],0)
    functions.glUniform2f(uniforms['viewport'],float(width),float(height))
    functions.glUniform1f(uniforms['phase'],float(phase))
    functions.glUniform1f(uniforms['intensity'],float(intensity))
    functions.glDrawArrays(0x0004,0,3)
    program.release();texture.release();vao.release()


class OffscreenFluidRenderer:
    """Use the production shader for diagnostics without showing a window."""
    def __init__(self,filename):
        self.context=QOpenGLContext()
        self.context.setFormat(_surface_format())
        if not self.context.create():raise RuntimeError('A native OpenGL context is unavailable')
        self.surface=QOffscreenSurface()
        self.surface.setFormat(self.context.format());self.surface.create()
        if not self.surface.isValid() or not self.context.makeCurrent(self.surface):
            raise RuntimeError('A native offscreen OpenGL surface is unavailable')
        self.program,self.texture,self.vao,self.uniforms=_create_resources(filename)
        self.query=QOpenGLTimerQuery()
        if not self.query.create():self.query=None
        self.framebuffer=None
        self.last_gpu_ms=None
        self.context.doneCurrent()

    def render(self,width,height,phase=.4,intensity=.73):
        if not self.context.makeCurrent(self.surface):raise RuntimeError('The offscreen vapor context was lost')
        if self.framebuffer is None or self.framebuffer.width()!=width or self.framebuffer.height()!=height:
            self.framebuffer=QOpenGLFramebufferObject(int(width),int(height))
        if not self.framebuffer.isValid() or not self.framebuffer.bind():
            raise RuntimeError('A full-resolution vapor framebuffer is unavailable')
        if self.query is not None:self.query.begin()
        _draw(self.context.functions(),self.program,self.texture,self.vao,self.uniforms,
              int(width),int(height),phase,intensity)
        if self.query is not None:self.query.end()
        image=self.framebuffer.toImage()
        if self.query is not None:self.last_gpu_ms=self.query.waitForResult()/1_000_000
        self.framebuffer.release();self.context.doneCurrent()
        return image

    def close(self):
        if not self.context.makeCurrent(self.surface):return
        self.framebuffer=None
        # Let the GL owners destruct while this context is current. Calling
        # destroy() first can double-release Qt's unparented timer-query owner.
        self.query=self.texture=self.vao=self.program=None
        self.context.doneCurrent();self.surface.destroy()

    def __enter__(self):return self
    def __exit__(self,*_):self.close()


class VaporGLSurface(QOpenGLWidget):
    """A full physical-pixel framebuffer below the existing native controls."""
    initialized=Signal(bool,str)
    def __init__(self, filename, parent=None):
        super().__init__(parent)
        self.filename=Path(filename)
        self.phase=.4;self.intensity=.73
        self.ready=False;self.error='';self.frame_count=0
        self.last_submit_ms=0.;self.last_gpu_ms=None
        self._program=self._texture=self._vao=self._query=None
        self._pending_query=False
        self.setObjectName('settings208FluidVapor')
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFormat(_surface_format())
        self.setUpdateBehavior(QOpenGLWidget.UpdateBehavior.NoPartialUpdate)
        application=QApplication.instance()
        if application is not None:application.aboutToQuit.connect(self.cleanup)

    def initializeGL(self):
        try:
            self._program,self._texture,self._vao,self._uniforms=_create_resources(self.filename,self)
            self._query=QOpenGLTimerQuery(self)
            if not self._query.create():self._query=None
            self.context().aboutToBeDestroyed.connect(self.cleanup)
            self.ready=True;self.initialized.emit(True,'OpenGL fluid shader')
        except Exception as error:
            self.error=str(error);self.ready=False;self.initialized.emit(False,self.error)

    def cleanup(self):
        if all(resource is None for resource in (self._query,self._texture,self._vao,self._program)):
            return
        if self.context() is not None:self.makeCurrent()
        for resource in (self._query,self._texture,self._vao):
            if resource is not None:resource.destroy()
        self._query=self._texture=self._vao=None
        if self._program is not None:self._program.removeAllShaders()
        self._program=None;self.ready=False
        if self.context() is not None:self.doneCurrent()

    def closeEvent(self,event):
        self.cleanup()
        super().closeEvent(event)

    def set_parameters(self,phase,intensity):
        self.phase=float(phase);self.intensity=float(intensity);self.update()

    def paintGL(self):
        functions=self.context().functions()
        if not self.ready:
            functions.glClearColor(4/255,13/255,31/255,1.)
            functions.glClear(0x00004000);return
        started=perf_counter()
        ratio=self.devicePixelRatioF()
        width,height=round(self.width()*ratio),round(self.height()*ratio)
        if self._query is not None and self._pending_query and self._query.isResultAvailable():
            self.last_gpu_ms=self._query.waitForResult()/1_000_000
            self._pending_query=False
        measure=self._query is not None and not self._pending_query
        if measure:self._query.begin()
        _draw(functions,self._program,self._texture,self._vao,self._uniforms,width,height,self.phase,self.intensity)
        if measure:self._query.end();self._pending_query=True
        self.last_submit_ms=(perf_counter()-started)*1000
        self.frame_count+=1
