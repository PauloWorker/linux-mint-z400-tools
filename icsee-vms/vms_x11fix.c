#define _GNU_SOURCE
#include <dlfcn.h>
#include <stddef.h>

/*
 * Correcao para o bug do Wine 10 (winex11.drv) com o iCSee VMS:
 * Quando a H264Play.dll tenta inicializar DirectDraw e cai para GDIRender,
 * o winex11 deixa um recorte (XSetClipRectangles) preso no GC da superficie
 * MIT-SHM da janela, escondendo os quadros de video que ja estao no buffer.
 *
 * Limpar o clip mask apenas no GC usado em XShmPutImage (x11drv_window_surface_flush)
 * permite que o video desenhado pelo GDIRender apareca normalmente na janela,
 * mantendo todo o recorte de janelas filhas do Win32/Qt intacto no buffer SHM.
 */

typedef unsigned long XID;
typedef XID Drawable;
typedef XID Pixmap;
typedef int Bool;

typedef Bool (*XShmPutImage_fn)(void *dpy, Drawable d, void *gc, void *image,
                                int src_x, int src_y, int dst_x, int dst_y,
                                unsigned int w, unsigned int h, Bool send_event);
typedef int (*XSetClipMask_fn)(void *dpy, void *gc, Pixmap pixmap);

static XShmPutImage_fn resolve_shm_put(void) {
    static XShmPutImage_fn fn = NULL;
    XShmPutImage_fn cached = __atomic_load_n(&fn, __ATOMIC_ACQUIRE);
    if (cached) return cached;

    cached = (XShmPutImage_fn)dlsym(RTLD_NEXT, "XShmPutImage");
    if (!cached) {
        void *h = dlopen("libXext.so.6", RTLD_LAZY | RTLD_LOCAL);
        if (h) cached = (XShmPutImage_fn)dlsym(h, "XShmPutImage");
    }
    if (cached) __atomic_store_n(&fn, cached, __ATOMIC_RELEASE);
    return cached;
}

static XSetClipMask_fn resolve_set_clip_mask(void) {
    static XSetClipMask_fn fn = NULL;
    XSetClipMask_fn cached = __atomic_load_n(&fn, __ATOMIC_ACQUIRE);
    if (cached) return cached;

    cached = (XSetClipMask_fn)dlsym(RTLD_NEXT, "XSetClipMask");
    if (!cached) {
        void *h = dlopen("libX11.so.6", RTLD_LAZY | RTLD_LOCAL);
        if (h) cached = (XSetClipMask_fn)dlsym(h, "XSetClipMask");
    }
    if (cached) __atomic_store_n(&fn, cached, __ATOMIC_RELEASE);
    return cached;
}

Bool XShmPutImage(void *dpy, Drawable d, void *gc, void *image,
                  int src_x, int src_y, int dst_x, int dst_y,
                  unsigned int w, unsigned int h, Bool send_event) {
    XShmPutImage_fn real_shm_put = resolve_shm_put();
    XSetClipMask_fn real_set_clip_mask = resolve_set_clip_mask();

    if (real_set_clip_mask && dpy && gc) {
        real_set_clip_mask(dpy, gc, 0 /* None */);
    }
    if (!real_shm_put) return 0;
    return real_shm_put(dpy, d, gc, image, src_x, src_y, dst_x, dst_y, w, h, send_event);
}
