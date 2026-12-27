/*
 * winprint — Captura de tela leve estilo Windows 10 (Shift + Super + S) em C + GTK 3.
 * - Seleciona area na tela congelada (ou tecla F para tela inteira, Esc/Botao direito cancela)
 * - Copia imediatamente como imagem PNG para a area de transferencia (Ctrl+V em qualquer app)
 * - Pergunta com miniatura se deseja salvar em ~/Pictures/PrintScreens/
 */

#define _POSIX_C_SOURCE 200809L

#include <cairo.h>
#include <errno.h>
#include <fcntl.h>
#include <gdk/gdkkeysyms.h>
#include <gtk/gtk.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

typedef struct {
    GtkWidget *window;
    GtkWidget *drawing_area;
    GdkPixbuf *full_shot;
    GdkSeat *grabbed_seat;
    GdkCursor *crosshair;
    int screen_w;
    int screen_h;

    gboolean dragging;
    gboolean has_selection;
    double start_x;
    double start_y;
    double cur_x;
    double cur_y;

    gboolean captured;
    GdkRectangle capture_rect;
} OverlayState;

static void get_normalized_rect(const OverlayState *st, GdkRectangle *rect) {
    double x1 = st->start_x < st->cur_x ? st->start_x : st->cur_x;
    double y1 = st->start_y < st->cur_y ? st->start_y : st->cur_y;
    double x2 = st->start_x > st->cur_x ? st->start_x : st->cur_x;
    double y2 = st->start_y > st->cur_y ? st->start_y : st->cur_y;

    if (x1 < 0) x1 = 0;
    if (y1 < 0) y1 = 0;
    if (x2 > st->screen_w) x2 = st->screen_w;
    if (y2 > st->screen_h) y2 = st->screen_h;

    rect->x = (int)floor(x1);
    rect->y = (int)floor(y1);
    rect->width = (int)ceil(x2 - x1);
    rect->height = (int)ceil(y2 - y1);

    if (rect->x + rect->width > st->screen_w) rect->width = st->screen_w - rect->x;
    if (rect->y + rect->height > st->screen_h) rect->height = st->screen_h - rect->y;
}

static gboolean copy_png_to_clipboard_xclip(const gchar *png_buf, gsize png_len) {
    int pipefd[2];
    if (pipe(pipefd) != 0) {
        return FALSE;
    }

    pid_t pid = fork();
    if (pid < 0) {
        close(pipefd[0]);
        close(pipefd[1]);
        return FALSE;
    }

    if (pid == 0) {
        close(pipefd[1]);
        dup2(pipefd[0], STDIN_FILENO);
        close(pipefd[0]);

        int devnull = open("/dev/null", O_WRONLY);
        if (devnull >= 0) {
            dup2(devnull, STDOUT_FILENO);
            dup2(devnull, STDERR_FILENO);
            close(devnull);
        }

        char *argv[] = {"xclip", "-selection", "clipboard", "-t", "image/png", NULL};
        execvp("xclip", argv);
        _exit(127);
    }

    close(pipefd[0]);
    gsize written = 0;
    while (written < png_len) {
        ssize_t n = write(pipefd[1], png_buf + written, png_len - written);
        if (n < 0) {
            if (errno == EINTR) continue;
            break;
        }
        written += (gsize)n;
    }
    close(pipefd[1]);

    int status = 0;
    while (waitpid(pid, &status, 0) < 0 && errno == EINTR) {}
    return (written == png_len) && WIFEXITED(status) && (WEXITSTATUS(status) == 0);
}

static void send_notification(const char *title, const char *body) {
    pid_t pid = fork();
    if (pid == 0) {
        int devnull = open("/dev/null", O_WRONLY);
        if (devnull >= 0) {
            dup2(devnull, STDOUT_FILENO);
            dup2(devnull, STDERR_FILENO);
            close(devnull);
        }
        char *argv[] = {"notify-send", "-t", "3500", "-i", "applets-screenshooter",
                        (char *)title, (char *)body, NULL};
        execvp("notify-send", argv);
        _exit(0);
    }
    if (pid > 0) {
        int status = 0;
        waitpid(pid, &status, WNOHANG);
    }
}

static void get_save_dir(char *out, size_t out_size) {
    const char *pics = g_get_user_special_dir(G_USER_DIRECTORY_PICTURES);
    if (pics && pics[0] != '\0') {
        snprintf(out, out_size, "%s/PrintScreens", pics);
    } else {
        const char *home = g_get_home_dir();
        snprintf(out, out_size, "%s/Pictures/PrintScreens", home ? home : "/tmp");
    }
}

static gboolean save_png_file(const gchar *png_buf, gsize png_len, char *saved_path, size_t path_size) {
    char dir[1024];
    get_save_dir(dir, sizeof(dir));
    if (g_mkdir_with_parents(dir, 0755) != 0) {
        return FALSE;
    }

    time_t now = time(NULL);
    struct tm tm_now;
    localtime_r(&now, &tm_now);

    char ts[64];
    strftime(ts, sizeof(ts), "%Y-%m-%d_%H-%M-%S", &tm_now);
    snprintf(saved_path, path_size, "%s/Print_%s.png", dir, ts);

    /* Evita sobrescrever se tirar dois prints no mesmo segundo */
    if (access(saved_path, F_OK) == 0) {
        for (int n = 1; n < 100; n++) {
            snprintf(saved_path, path_size, "%s/Print_%s_%02d.png", dir, ts, n);
            if (access(saved_path, F_OK) != 0) break;
        }
    }

    GError *err = NULL;
    gboolean ok = g_file_set_contents(saved_path, png_buf, (gssize)png_len, &err);
    if (!ok && err) {
        fprintf(stderr, "Erro ao salvar arquivo: %s\n", err->message);
        g_error_free(err);
    }
    return ok;
}

static gboolean ask_and_save_dialog(GdkPixbuf *crop, const gchar *png_buf, gsize png_len, gboolean copied_ok) {
    GtkWidget *dialog = gtk_dialog_new_with_buttons(
        "Captura de Tela",
        NULL,
        GTK_DIALOG_MODAL,
        "Não salvar", GTK_RESPONSE_CANCEL,
        "Salvar", GTK_RESPONSE_ACCEPT,
        NULL);

    gtk_window_set_position(GTK_WINDOW(dialog), GTK_WIN_POS_CENTER);
    gtk_window_set_keep_above(GTK_WINDOW(dialog), TRUE);
    gtk_window_set_resizable(GTK_WINDOW(dialog), FALSE);
    gtk_window_set_icon_name(GTK_WINDOW(dialog), "applets-screenshooter");
    gtk_dialog_set_default_response(GTK_DIALOG(dialog), GTK_RESPONSE_ACCEPT);

    GtkWidget *save_btn = gtk_dialog_get_widget_for_response(GTK_DIALOG(dialog), GTK_RESPONSE_ACCEPT);
    if (save_btn) {
        gtk_style_context_add_class(gtk_widget_get_style_context(save_btn), "suggested-action");
    }

    GtkWidget *content = gtk_dialog_get_content_area(GTK_DIALOG(dialog));
    gtk_container_set_border_width(GTK_CONTAINER(content), 14);
    gtk_box_set_spacing(GTK_BOX(content), 10);

    /* Miniatura proporcional (max 340x190 px) */
    int cw = gdk_pixbuf_get_width(crop);
    int ch = gdk_pixbuf_get_height(crop);
    double scale = 1.0;
    if (cw > 340) scale = 340.0 / (double)cw;
    if (ch * scale > 190.0) scale = 190.0 / (double)ch;
    int tw = (int)fmax(1.0, round(cw * scale));
    int th = (int)fmax(1.0, round(ch * scale));

    GdkPixbuf *thumb = gdk_pixbuf_scale_simple(crop, tw, th, GDK_INTERP_BILINEAR);
    if (thumb) {
        GtkWidget *frame = gtk_frame_new(NULL);
        gtk_frame_set_shadow_type(GTK_FRAME(frame), GTK_SHADOW_IN);
        GtkWidget *img = gtk_image_new_from_pixbuf(thumb);
        gtk_container_add(GTK_CONTAINER(frame), img);
        gtk_widget_set_halign(frame, GTK_ALIGN_CENTER);
        gtk_box_pack_start(GTK_BOX(content), frame, FALSE, FALSE, 0);
        g_object_unref(thumb);
    }

    char dir[1024];
    get_save_dir(dir, sizeof(dir));

    char markup[1536];
    snprintf(
        markup,
        sizeof(markup),
        "<b>%s</b> (%d × %d px)\n<span size='small'>Deseja salvar a imagem em <b>%s</b>?</span>",
        copied_ok ? "Copiado para a área de transferência! (Pronto para Ctrl+V)"
                  : "Captura concluída!",
        cw,
        ch,
        dir);

    GtkWidget *lbl = gtk_label_new(NULL);
    gtk_label_set_markup(GTK_LABEL(lbl), markup);
    gtk_label_set_justify(GTK_LABEL(lbl), GTK_JUSTIFY_CENTER);
    gtk_label_set_line_wrap(GTK_LABEL(lbl), TRUE);
    gtk_box_pack_start(GTK_BOX(content), lbl, FALSE, FALSE, 4);

    gtk_widget_show_all(dialog);
    gtk_window_present(GTK_WINDOW(dialog));

    gint resp = gtk_dialog_run(GTK_DIALOG(dialog));
    gtk_widget_destroy(dialog);

    while (gtk_events_pending()) {
        gtk_main_iteration();
    }

    if (resp == GTK_RESPONSE_ACCEPT) {
        char saved_path[1200];
        if (save_png_file(png_buf, png_len, saved_path, sizeof(saved_path))) {
            send_notification("Print salvo!", saved_path);
            return TRUE;
        }
    }
    return FALSE;
}

static gboolean on_draw(GtkWidget *widget, cairo_t *cr, gpointer user_data) {
    OverlayState *st = (OverlayState *)user_data;
    (void)widget;

    /* Desenha screenshot congelada */
    gdk_cairo_set_source_pixbuf(cr, st->full_shot, 0, 0);
    cairo_paint(cr);

    /* Camada escura estilo Windows 10 */
    cairo_set_source_rgba(cr, 0.0, 0.0, 0.0, 0.48);
    cairo_paint(cr);

    /* Recorte iluminado da selecao */
    if (st->has_selection) {
        GdkRectangle r;
        get_normalized_rect(st, &r);

        if (r.width > 1 && r.height > 1) {
            cairo_save(cr);
            cairo_rectangle(cr, r.x, r.y, r.width, r.height);
            cairo_clip(cr);
            gdk_cairo_set_source_pixbuf(cr, st->full_shot, 0, 0);
            cairo_paint(cr);
            cairo_restore(cr);

            /* Borda nitida azul-claro + contorno externo escuro */
            cairo_set_line_width(cr, 2.0);
            cairo_set_source_rgba(cr, 0.22, 0.74, 0.97, 0.98);
            cairo_rectangle(cr, r.x + 1.0, r.y + 1.0, r.width - 2.0, r.height - 2.0);
            cairo_stroke(cr);

            /* Etiqueta com dimensoes (LxA px) */
            char dim[48];
            snprintf(dim, sizeof(dim), "%d × %d px", r.width, r.height);
            cairo_select_font_face(cr, "Sans", CAIRO_FONT_SLANT_NORMAL, CAIRO_FONT_WEIGHT_BOLD);
            cairo_set_font_size(cr, 12.0);
            cairo_text_extents_t ext;
            cairo_text_extents(cr, dim, &ext);

            double bx = r.x;
            double by = r.y - ext.height - 14.0;
            if (by < 44.0) by = r.y + 6.0;
            double bw = ext.width + 14.0;
            double bh = ext.height + 10.0;
            if (bx + bw > st->screen_w - 4) bx = st->screen_w - bw - 4;

            cairo_set_source_rgba(cr, 0.08, 0.09, 0.12, 0.85);
            cairo_rectangle(cr, bx, by, bw, bh);
            cairo_fill(cr);

            cairo_set_source_rgba(cr, 1.0, 1.0, 1.0, 0.98);
            cairo_move_to(cr, bx + 7.0, by + ext.height + 4.0);
            cairo_show_text(cr, dim);
        }
    }

    /* Barra superior discreta com instrucoes estilo Windows 10 */
    const char *hint = "Arraste para recortar  •  [F] Tela inteira  •  [Esc / Botão direito] Cancelar";
    cairo_select_font_face(cr, "Sans", CAIRO_FONT_SLANT_NORMAL, CAIRO_FONT_WEIGHT_NORMAL);
    cairo_set_font_size(cr, 13.0);
    cairo_text_extents_t hext;
    cairo_text_extents(cr, hint, &hext);

    double pw = hext.width + 28.0;
    double ph = 30.0;
    double px = (st->screen_w - pw) / 2.0;
    double py = 12.0;

    cairo_set_source_rgba(cr, 0.10, 0.11, 0.14, 0.88);
    cairo_rectangle(cr, px, py, pw, ph);
    cairo_fill(cr);

    cairo_set_line_width(cr, 1.0);
    cairo_set_source_rgba(cr, 1.0, 1.0, 1.0, 0.22);
    cairo_rectangle(cr, px + 0.5, py + 0.5, pw - 1.0, ph - 1.0);
    cairo_stroke(cr);

    cairo_set_source_rgba(cr, 0.96, 0.97, 0.98, 0.96);
    cairo_move_to(cr, px + 14.0, py + 20.0);
    cairo_show_text(cr, hint);

    return FALSE;
}

static gboolean on_button_press(GtkWidget *widget, GdkEventButton *ev, gpointer user_data) {
    OverlayState *st = (OverlayState *)user_data;
    if (ev->button == 3) {
        /* Botao direito cancela */
        st->captured = FALSE;
        gtk_main_quit();
        return TRUE;
    }
    if (ev->button == 1) {
        st->dragging = TRUE;
        st->has_selection = TRUE;
        st->start_x = ev->x;
        st->start_y = ev->y;
        st->cur_x = ev->x;
        st->cur_y = ev->y;
        gtk_widget_queue_draw(widget);
        return TRUE;
    }
    return FALSE;
}

static gboolean on_motion(GtkWidget *widget, GdkEventMotion *ev, gpointer user_data) {
    OverlayState *st = (OverlayState *)user_data;
    if (st->dragging) {
        st->cur_x = ev->x;
        st->cur_y = ev->y;
        gtk_widget_queue_draw(widget);
        return TRUE;
    }
    return FALSE;
}

static gboolean on_button_release(GtkWidget *widget, GdkEventButton *ev, gpointer user_data) {
    OverlayState *st = (OverlayState *)user_data;
    (void)widget;
    if (ev->button == 1 && st->dragging) {
        st->dragging = FALSE;
        st->cur_x = ev->x;
        st->cur_y = ev->y;
        GdkRectangle r;
        get_normalized_rect(st, &r);
        if (r.width >= 5 && r.height >= 5) {
            st->capture_rect = r;
            st->captured = TRUE;
            gtk_main_quit();
        } else {
            /* Clique acidental muito pequeno apenas limpa a selecao */
            st->has_selection = FALSE;
            gtk_widget_queue_draw(st->drawing_area);
        }
        return TRUE;
    }
    return FALSE;
}

static gboolean on_key_press(GtkWidget *widget, GdkEventKey *ev, gpointer user_data) {
    OverlayState *st = (OverlayState *)user_data;
    (void)widget;
    if (ev->keyval == GDK_KEY_Escape) {
        st->captured = FALSE;
        gtk_main_quit();
        return TRUE;
    }
    if (ev->keyval == GDK_KEY_f || ev->keyval == GDK_KEY_F) {
        st->capture_rect.x = 0;
        st->capture_rect.y = 0;
        st->capture_rect.width = st->screen_w;
        st->capture_rect.height = st->screen_h;
        st->captured = TRUE;
        gtk_main_quit();
        return TRUE;
    }
    return FALSE;
}

static void release_grab(OverlayState *st) {
    if (st->grabbed_seat) {
        gdk_seat_ungrab(st->grabbed_seat);
        st->grabbed_seat = NULL;
    }
    if (st->crosshair) {
        g_object_unref(st->crosshair);
        st->crosshair = NULL;
    }
}

static gboolean try_grab_seat(gpointer user_data) {
    OverlayState *st = (OverlayState *)user_data;
    if (!st->window || !gtk_widget_get_mapped(st->window)) {
        return G_SOURCE_REMOVE;
    }
    GdkWindow *gdk_win = gtk_widget_get_window(st->window);
    if (!gdk_win) {
        return G_SOURCE_REMOVE;
    }

    GdkDisplay *dpy = gdk_window_get_display(gdk_win);
    GdkSeat *seat = gdk_display_get_default_seat(dpy);
    if (!seat) {
        return G_SOURCE_REMOVE;
    }

    if (!st->crosshair) {
        st->crosshair = gdk_cursor_new_for_display(dpy, GDK_CROSSHAIR);
    }

    GdkGrabStatus status = gdk_seat_grab(
        seat,
        gdk_win,
        GDK_SEAT_CAPABILITY_KEYBOARD | GDK_SEAT_CAPABILITY_ALL_POINTING,
        TRUE,
        st->crosshair,
        NULL,
        NULL,
        NULL);

    if (status == GDK_GRAB_SUCCESS) {
        st->grabbed_seat = seat;
        return G_SOURCE_REMOVE;
    }

    /* Se o WM ainda estiver soltando o atalho Shift+Super+S, tenta novamente em 25ms */
    static int attempts = 0;
    attempts++;
    if (attempts < 25) {
        return G_SOURCE_CONTINUE;
    }
    return G_SOURCE_REMOVE;
}

static gboolean on_map_event(GtkWidget *widget, GdkEvent *ev, gpointer user_data) {
    (void)widget;
    (void)ev;
    OverlayState *st = (OverlayState *)user_data;
    if (try_grab_seat(st) == G_SOURCE_CONTINUE) {
        g_timeout_add(25, try_grab_seat, st);
    }
    return FALSE;
}

static void on_realize(GtkWidget *widget, gpointer user_data) {
    (void)user_data;
    GdkWindow *gdk_win = gtk_widget_get_window(widget);
    if (gdk_win) {
        GdkDisplay *dpy = gdk_window_get_display(gdk_win);
        GdkCursor *cursor = gdk_cursor_new_for_display(dpy, GDK_CROSSHAIR);
        gdk_window_set_cursor(gdk_win, cursor);
        g_object_unref(cursor);
    }
}

static int acquire_single_instance_lock(void) {
    char lock_path[128];
    snprintf(lock_path, sizeof(lock_path), "/tmp/winprint-%u.lock", (unsigned)getuid());
    int fd = open(lock_path, O_CREAT | O_RDWR | O_CLOEXEC, 0600);
    if (fd < 0) return -1;
    if (flock(fd, LOCK_EX | LOCK_NB) != 0) {
        close(fd);
        return -1;
    }
    return fd;
}

int main(int argc, char **argv) {
    gboolean test_mode = FALSE;
    gboolean test_save = FALSE;
    GdkRectangle test_rect = {0, 0, 0, 0};

    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--help") == 0 || strcmp(argv[i], "-h") == 0) {
            printf("Uso: winprint [--test-rect X,Y,W,H [--save]]\n");
            printf("  Sem argumentos: abre a selecao em tela cheia (estilo Shift+Win+S).\n");
            return 0;
        } else if (strcmp(argv[i], "--test-rect") == 0 && i + 1 < argc) {
            if (sscanf(argv[++i], "%d,%d,%d,%d",
                       &test_rect.x, &test_rect.y, &test_rect.width, &test_rect.height) == 4) {
                test_mode = TRUE;
            }
        } else if (strcmp(argv[i], "--save") == 0) {
            test_save = TRUE;
        }
    }

    int lock_fd = acquire_single_instance_lock();
    if (lock_fd < 0) {
        /* Ja existe uma instancia aberta */
        return 0;
    }

    gtk_init(&argc, &argv);

    GdkWindow *root = gdk_get_default_root_window();
    if (!root) {
        fprintf(stderr, "Erro: nao foi possivel acessar a tela X11.\n");
        close(lock_fd);
        return 1;
    }

    int screen_w = gdk_window_get_width(root);
    int screen_h = gdk_window_get_height(root);

    GdkPixbuf *full_shot = gdk_pixbuf_get_from_window(root, 0, 0, screen_w, screen_h);
    if (!full_shot) {
        fprintf(stderr, "Erro: falha ao capturar a tela.\n");
        close(lock_fd);
        return 1;
    }

    OverlayState st;
    memset(&st, 0, sizeof(st));
    st.full_shot = full_shot;
    st.screen_w = screen_w;
    st.screen_h = screen_h;

    if (test_mode) {
        if (test_rect.x < 0) test_rect.x = 0;
        if (test_rect.y < 0) test_rect.y = 0;
        if (test_rect.x + test_rect.width > screen_w) test_rect.width = screen_w - test_rect.x;
        if (test_rect.y + test_rect.height > screen_h) test_rect.height = screen_h - test_rect.y;
        st.capture_rect = test_rect;
        st.captured = (test_rect.width > 0 && test_rect.height > 0);
    } else {
        /* GTK_WINDOW_POPUP (override-redirect): cobre 100% da tela incluindo painel, sem interferencia do WM */
        st.window = gtk_window_new(GTK_WINDOW_POPUP);
        gtk_window_set_decorated(GTK_WINDOW(st.window), FALSE);
        gtk_window_set_keep_above(GTK_WINDOW(st.window), TRUE);
        gtk_window_set_skip_taskbar_hint(GTK_WINDOW(st.window), TRUE);
        gtk_window_set_skip_pager_hint(GTK_WINDOW(st.window), TRUE);
        gtk_widget_set_size_request(st.window, screen_w, screen_h);
        gtk_window_move(GTK_WINDOW(st.window), 0, 0);
        gtk_window_resize(GTK_WINDOW(st.window), screen_w, screen_h);

        st.drawing_area = gtk_drawing_area_new();
        gtk_widget_set_can_focus(st.drawing_area, TRUE);
        gtk_widget_add_events(
            st.drawing_area,
            GDK_BUTTON_PRESS_MASK | GDK_BUTTON_RELEASE_MASK | GDK_POINTER_MOTION_MASK | GDK_KEY_PRESS_MASK);
        gtk_container_add(GTK_CONTAINER(st.window), st.drawing_area);

        g_signal_connect(st.drawing_area, "draw", G_CALLBACK(on_draw), &st);
        g_signal_connect(st.drawing_area, "button-press-event", G_CALLBACK(on_button_press), &st);
        g_signal_connect(st.drawing_area, "button-release-event", G_CALLBACK(on_button_release), &st);
        g_signal_connect(st.drawing_area, "motion-notify-event", G_CALLBACK(on_motion), &st);
        g_signal_connect(st.window, "key-press-event", G_CALLBACK(on_key_press), &st);
        g_signal_connect(st.window, "realize", G_CALLBACK(on_realize), &st);
        g_signal_connect(st.window, "map-event", G_CALLBACK(on_map_event), &st);
        g_signal_connect(st.window, "destroy", G_CALLBACK(gtk_main_quit), NULL);

        gtk_widget_show_all(st.window);
        gtk_widget_grab_focus(st.drawing_area);
        gtk_main();

        release_grab(&st);
        gtk_widget_hide(st.window);
        gtk_widget_destroy(st.window);
        while (gtk_events_pending()) {
            gtk_main_iteration();
        }
    }

    if (st.captured) {
        GdkPixbuf *sub = gdk_pixbuf_new_subpixbuf(
            full_shot,
            st.capture_rect.x,
            st.capture_rect.y,
            st.capture_rect.width,
            st.capture_rect.height);

        if (sub) {
            GdkPixbuf *crop = gdk_pixbuf_copy(sub);
            g_object_unref(sub);

            if (crop) {
                gchar *png_buf = NULL;
                gsize png_len = 0;
                GError *err = NULL;

                if (gdk_pixbuf_save_to_buffer(crop, &png_buf, &png_len, "png", &err,
                                              "compression", "6", NULL)) {
                    /* Copia imediatamente como image/png para a area de transferencia */
                    gboolean copied = copy_png_to_clipboard_xclip(png_buf, png_len);
                    if (!copied) {
                        GtkClipboard *cb = gtk_clipboard_get(GDK_SELECTION_CLIPBOARD);
                        gtk_clipboard_set_image(cb, crop);
                        gtk_clipboard_store(cb);
                    }

                    if (test_mode) {
                        printf("TEST_CAPTURED %dx%d png=%zu clipboard_xclip=%s\n",
                               st.capture_rect.width, st.capture_rect.height,
                               (size_t)png_len, copied ? "OK" : "FALLBACK");
                        if (test_save) {
                            char saved_path[1200];
                            if (save_png_file(png_buf, png_len, saved_path, sizeof(saved_path))) {
                                printf("TEST_SAVED %s\n", saved_path);
                            }
                        }
                    } else {
                        ask_and_save_dialog(crop, png_buf, png_len, copied);
                    }
                    g_free(png_buf);
                } else if (err) {
                    fprintf(stderr, "Erro ao codificar PNG: %s\n", err->message);
                    g_error_free(err);
                }
                g_object_unref(crop);
            }
        }
    }

    g_object_unref(full_shot);
    close(lock_fd);
    return 0;
}
