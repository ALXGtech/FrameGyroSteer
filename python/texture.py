"""Persistent GLX texture submission; importing this module never opens a display."""
import ctypes as C
import time


def bind(library, name, result, *args):
    fn = getattr(library, name)
    fn.restype, fn.argtypes = result, args
    return fn


def read_overlay_image(overlay, handle, width, height):
    from PIL import Image
    buffer = (C.c_ubyte*(width*height*4))()
    if overlay.getOverlayImageData(handle, buffer, C.sizeof(buffer)) != (width, height):
        raise RuntimeError('Unexpected native overlay dimensions')
    image = Image.frombytes('RGBA', (width, height), bytes(buffer))
    bounds = overlay.getOverlayTextureBounds(handle)
    if sorted((bounds.uMin, bounds.uMax)) != [0., 1.] or sorted((bounds.vMin, bounds.vMax)) != [0., 1.]:
        raise RuntimeError('Readback requires full-image texture bounds')
    # Native readback retains backend row order, unlike the composited panel.
    if bounds.uMin > bounds.uMax:
        image = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    if bounds.vMin > bounds.vMax:
        image = image.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    return image


class NativeTexture:
    def __init__(self, width, height):
        if type(width) is not int or type(height) is not int or not 0 < width <= 4096 or not 0 < height <= 4096:
            raise ValueError('Invalid texture dimensions')
        self.width, self.height = width, height
        self.window = self.context = None
        self.texture_id = 0
        self.video = False
        self.sdl = C.CDLL('libSDL2-2.0.so.0')
        for name, result, args in [
            ('SDL_GetError', C.c_char_p, ()),
            ('SDL_SetHint', C.c_int, (C.c_char_p, C.c_char_p)),
            ('SDL_VideoInit', C.c_int, (C.c_char_p,)),
            ('SDL_VideoQuit', None, ()),
            ('SDL_GL_SetAttribute', C.c_int, (C.c_int, C.c_int)),
            ('SDL_CreateWindow', C.c_void_p, (C.c_char_p, C.c_int, C.c_int, C.c_int, C.c_int, C.c_uint)),
            ('SDL_DestroyWindow', None, (C.c_void_p,)),
            ('SDL_GL_CreateContext', C.c_void_p, (C.c_void_p,)),
            ('SDL_GL_DeleteContext', None, (C.c_void_p,)),
            ('SDL_GL_MakeCurrent', C.c_int, (C.c_void_p, C.c_void_p)),
            ('SDL_GL_GetProcAddress', C.c_void_p, (C.c_char_p,)),
            ('SDL_PumpEvents', None, ()),
        ]:
            bind(self.sdl, name, result, *args)
        try:
            # IVROverlay has no Submit_IsEgl flag; use an explicit X11/GLX context.
            self.sdl.SDL_SetHint(b'SDL_VIDEO_X11_FORCE_EGL', b'0')
            self.check_sdl(self.sdl.SDL_VideoInit(b'x11'), 'SDL_VideoInit')
            self.video = True
            for attribute, value in ((17, 3), (18, 3), (21, 1), (5, 0)):
                self.check_sdl(self.sdl.SDL_GL_SetAttribute(attribute, value), 'SDL_GL_SetAttribute')
            self.window = self.sdl.SDL_CreateWindow(b'FrameGyroSteer texture', 0, 0, 1, 1, 0x2 | 0x8)
            if not self.window:
                self.fail_sdl('SDL_CreateWindow')
            self.context = self.sdl.SDL_GL_CreateContext(self.window)
            if not self.context:
                self.fail_sdl('SDL_GL_CreateContext')
            self.check_sdl(self.sdl.SDL_GL_MakeCurrent(self.window, self.context), 'SDL_GL_MakeCurrent')
            self.glx = C.CDLL('libGLX.so.0')
            if not bind(self.glx, 'glXGetCurrentContext', C.c_void_p)():
                raise RuntimeError('OpenVR overlay requires a current GLX context')
            for name, result, args in [
                ('glGetError', C.c_uint, ()),
                ('glGetString', C.c_char_p, (C.c_uint,)),
                ('glGetIntegerv', None, (C.c_uint, C.POINTER(C.c_int))),
                ('glGenTextures', None, (C.c_int, C.POINTER(C.c_uint))),
                ('glDeleteTextures', None, (C.c_int, C.POINTER(C.c_uint))),
                ('glBindTexture', None, (C.c_uint, C.c_uint)),
                ('glTexParameteri', None, (C.c_uint, C.c_uint, C.c_int)),
                ('glPixelStorei', None, (C.c_uint, C.c_int)),
                ('glTexImage2D', None, (C.c_uint, C.c_int, C.c_int, C.c_int, C.c_int,
                                      C.c_int, C.c_uint, C.c_uint, C.c_void_p)),
                ('glTexSubImage2D', None, (C.c_uint, C.c_int, C.c_int, C.c_int, C.c_int,
                                         C.c_int, C.c_uint, C.c_uint, C.c_void_p)),
                ('glGetTexImage', None, (C.c_uint, C.c_int, C.c_uint, C.c_uint, C.c_void_p)),
                ('glFinish', None, ()),
            ]:
                address = self.sdl.SDL_GL_GetProcAddress(name.encode('ascii'))
                if not address:
                    raise RuntimeError('Missing GL entry point: '+name)
                setattr(self, name, C.CFUNCTYPE(result, *args)(address))
            self.renderer = (self.glGetString(0x1F01) or b'').decode('ascii', errors='replace')
            if not self.renderer or any(s in self.renderer.lower() for s in ('llvmpipe', 'softpipe')):
                raise RuntimeError('Hardware GL renderer required: '+self.renderer)
            limit = C.c_int()
            self.glGetIntegerv(0x0D33, C.byref(limit))
            if max(width, height) > limit.value:
                raise RuntimeError('Texture exceeds GL_MAX_TEXTURE_SIZE')
            texture = C.c_uint()
            self.glGenTextures(1, C.byref(texture))
            self.texture_id = texture.value
            if not self.texture_id:
                raise RuntimeError('GL returned an invalid texture name')
            self.glBindTexture(0x0DE1, self.texture_id)
            for parameter, value in ((0x2801, 0x2601), (0x2800, 0x2601),
                                     (0x2802, 0x812F), (0x2803, 0x812F)):
                self.glTexParameteri(0x0DE1, parameter, value)
            self.glPixelStorei(0x0CF5, 1)
            self.glTexImage2D(0x0DE1, 0, 0x8058, width, height, 0, 0x1908, 0x1401, None)
            self.finish()
        except BaseException:
            self.close()
            raise

    def fail_sdl(self, operation):
        detail = (self.sdl.SDL_GetError() or b'unknown error').decode('utf-8', errors='replace')
        raise RuntimeError(operation+': '+detail)

    def check_sdl(self, result, operation):
        if result < 0:
            self.fail_sdl(operation)

    def upload(self, raw):
        if not self.texture_id or len(raw) != self.width*self.height*4:
            raise ValueError('Invalid or closed RGBA texture upload')
        self.sdl.SDL_PumpEvents()
        self.glBindTexture(0x0DE1, self.texture_id)
        self.glPixelStorei(0x0CF5, 1)
        self.glTexSubImage2D(0x0DE1, 0, 0, 0, self.width, self.height, 0x1908, 0x1401, C.c_char_p(raw))
        self.finish()

    def finish(self):
        self.glFinish()
        error = self.glGetError()
        if error:
            raise RuntimeError(f'OpenGL error: {error:#x}')

    def readback(self):
        if not self.texture_id:
            raise RuntimeError('Texture is closed')
        buffer = (C.c_ubyte*(self.width*self.height*4))()
        self.glBindTexture(0x0DE1, self.texture_id)
        self.glGetTexImage(0x0DE1, 0, 0x1908, 0x1401, buffer)
        self.finish()
        return bytes(buffer)

    def close(self):
        try:
            if self.texture_id:
                texture = C.c_uint(self.texture_id)
                self.glDeleteTextures(1, C.byref(texture))
                self.texture_id = 0
        finally:
            if self.context:
                self.sdl.SDL_GL_DeleteContext(self.context)
                self.context = None
            if self.window:
                self.sdl.SDL_DestroyWindow(self.window)
                self.window = None
            if self.video:
                self.sdl.SDL_VideoQuit()
                self.video = False


class TextureRenderer:
    def __init__(self, vr, overlay, handle, width, height):
        self.size = (width, height)
        self.native = NativeTexture(width, height)
        self.overlay, self.handle = overlay, handle
        try:
            self.texture = vr.Texture_t(self.native.texture_id, vr.TextureType_OpenGL, vr.ColorSpace_Gamma)
            # Pillow rows start at the top; GL textures start at the bottom.
            overlay.setOverlayTextureBounds(handle, vr.VRTextureBounds_t(0., 1., 1., 0.))
        except BaseException:
            self.native.close()
            raise
        self.next_upload = 0.
        self.last_raw = self.last_image = None
        self.closed = False

    def ready(self):
        return not self.closed and time.monotonic() >= self.next_upload

    def submit(self, image):
        if self.closed:
            raise RuntimeError('Renderer is closed')
        if image.mode != 'RGBA' or image.size != self.size:
            raise ValueError('Overlay requires fixed-size RGBA images')
        if not self.ready() or image is self.last_image:
            return False
        raw = image.tobytes()
        if raw == self.last_raw:
            self.last_image = image
            return False
        self.native.upload(raw)
        try:
            self.overlay.setOverlayTexture(self.handle, self.texture)
        finally:
            # Complete the runtime's GL copy before modifying this same texture again.
            self.native.finish()
        self.last_raw, self.last_image = raw, image
        self.next_upload = time.monotonic()+1/30
        return True

    def close(self):
        # The owner must disconnect OpenVR before releasing this graphics context.
        if not self.closed:
            self.closed = True
            self.native.close()
