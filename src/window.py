import os
import re
import tempfile
import threading
import shutil
import urllib.parse
import gettext

import cairo
import gi

gi.require_version("Gst", "1.0")
gi.require_version("GstPbutils", "1.0")
from gi.repository import (
    Adw,
    Gdk,
    GdkPixbuf,
    Gio,
    GLib,
    GObject,
    Gst,
    GstPbutils,
    Gtk,
)

from .dvd_engine import DVDEngine, ProcessCancelledError

_ = gettext.gettext
Gst.init(None)

CSS_STYLES = """
preferencesgroup > box label.dim-label,
preferencesgroup label.dim-label.caption,
preferencesgroup .dim-label {
    font-size: 8.5pt;
}
list.transparent-list {
    background-color: transparent;
}
list.transparent-list > row {
    background-color: transparent;
}
list.transparent-list > row:hover {
    background-color: rgba(255, 255, 255, 0.04);
}
row.row-divider {
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}
row.no-padding-row {
    padding: 0px;
}
statuspage.empty-status .icon {
    -gtk-icon-size: 64px;
    margin-bottom: 8px;
    opacity: 0.65;
}
statuspage.empty-status .title {
    font-size: 13pt;
    font-weight: 700;
    margin-bottom: 2px;
}
statuspage.empty-status .description {
    font-size: 10pt;
    margin-top: 0px;
    opacity: 0.72;
}
label.empty-note {
    font-size: 8.5pt;
    opacity: 0.55;
    margin-top: 6px;
}
.tv-screen,
.tv-screen statuspage,
.tv-screen picture {
    background-color: #000000;
    color: #ffffff;
}
label.format-badge {
    background-color: rgba(53, 132, 228, 0.22);
    color: #78aeed;
    border: none;
    border-radius: 5px;
    padding: 2px 6px;
    font-size: 7.5pt;
    font-weight: 800;
}
list.audio-list row .subtitle {
    opacity: 1.0;
}
window:backdrop button.dim-on-backdrop,
window:backdrop label.format-badge,
window:backdrop list.audio-list row .subtitle {
    opacity: 0.45;
}
.drop-highlight {
    outline: 2px dashed #62a0ea;
    outline-offset: -4px;
    background-color: rgba(53, 132, 228, 0.12);
}
"""


class Aspect16x9Bin(Adw.Bin):
    """Contenedor auxiliar que notifica cambios de tamaño de ventana tras el layout."""

    __gtype_name__ = "Aspect16x9Bin"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._resize_cb = None
        self._last_dims = (0, 0)
        self.set_size_request(-1, 236)

    def do_snapshot(self, snapshot):
        root = self.get_root()
        rw = root.get_width() if root else 0
        rh = root.get_height() if root else 0
        dims = (rw, rh)
        last_dims = getattr(self, "_last_dims", (0, 0))
        if dims != last_dims:
            self._last_dims = dims
            cb = getattr(self, "_resize_cb", None)
            if cb:
                GLib.idle_add(cb)
        Adw.Bin.do_snapshot(self, snapshot)


@Gtk.Template(resource_path="/io/github/marcopcabrera/hifidvdmaker/window.ui")
class HiFiDvdMakerWindow(Adw.ApplicationWindow):
    __gtype_name__ = "HiFiDvdMakerWindow"

    box_contenedor_raiz = Gtk.Template.Child()
    col_audio = Gtk.Template.Child()
    group_portada = Gtk.Template.Child()
    card_portada = Gtk.Template.Child()
    box_preview = Gtk.Template.Child()
    group_ajustes = Gtk.Template.Child()

    btn_add_audio = Gtk.Template.Child()
    btn_clear_audio = Gtk.Template.Child()
    list_audio_files = Gtk.Template.Child()
    btn_select_cover = Gtk.Template.Child()
    btn_remove_cover = Gtk.Template.Child()
    row_portada = Gtk.Template.Child()
    preview_stack = Gtk.Template.Child()
    img_preview = Gtk.Template.Child()
    combo_sistema_tv = Gtk.Template.Child()
    combo_formato_audio = Gtk.Template.Child()
    combo_tipo_dvd = Gtk.Template.Child()
    switch_normalizar = Gtk.Template.Child()
    combo_tipo_salida = Gtk.Template.Child()
    btn_select_output = Gtk.Template.Child()
    row_destino = Gtk.Template.Child()
    btn_generar = Gtk.Template.Child()
    progress_espacio = Gtk.Template.Child()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

        self.set_icon_name("io.github.marcopcabrera.HiFiDvdMaker")
        self.settings = Gio.Settings.new("io.github.marcopcabrera.HiFiDvdMaker")

        self.audio_files = []
        self.cover_path = None
        self.output_path = None
        self.temp_preview_path = None
        self.progreso_win = None
        self.current_engine = None

        css_provider = Gtk.CssProvider()
        css_provider.load_from_string(CSS_STYLES)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            css_provider,
            Gtk.STYLE_PROVIDER_PRIORITY_USER,
        )

        if hasattr(self, "preview_stack") and self.preview_stack:
            self.preview_stack.set_overflow(Gtk.Overflow.HIDDEN)
            self.preview_stack.add_css_class("tv-screen")

        self.setup_window_actions()
        self.setup_drag_and_drop()
        self._last_win_dims = (0, 0)
        self.add_tick_callback(self._on_frame_tick)

        self.btn_add_audio.connect(
            "clicked", lambda b: self.activate_action("win.add-audio", None)
        )
        self.btn_clear_audio.connect(
            "clicked", self.on_clear_audio_clicked
        )
        self.btn_select_cover.connect(
            "clicked", lambda b: self.activate_action("win.select-cover", None)
        )
        self.btn_remove_cover.connect(
            "clicked", self.on_remove_cover_clicked
        )
        self.btn_select_output.connect(
            "clicked", lambda b: self.activate_action("win.select-output", None)
        )
        self.btn_generar.connect(
            "clicked", lambda b: self.activate_action("win.generate-dvd", None)
        )

        self.list_audio_files.add_css_class("audio-list")
        self.btn_add_audio.add_css_class("dim-on-backdrop")
        self.btn_select_cover.add_css_class("dim-on-backdrop")
        self.btn_select_output.add_css_class("dim-on-backdrop")

        self.combo_sistema_tv.connect(
            "notify::selected", self.on_sistema_tv_changed
        )
        self.combo_formato_audio.connect(
            "notify::selected", self.on_formato_audio_changed
        )
        self.combo_tipo_dvd.connect(
            "notify::selected", self.on_tipo_dvd_changed
        )
        self.combo_tipo_salida.connect(
            "notify::selected", self.on_tipo_salida_changed
        )

        self.switch_normalizar.set_active(False)

        formato_guardado = self.settings.get_string("audio-format")
        idx_inicial = 1 if formato_guardado == "ac3" else 0
        self.combo_formato_audio.set_selected(idx_inicial)

        # Estado vacío centrado nativo para lista de pistas
        status_empty = Adw.StatusPage()
        status_empty.set_icon_name("audio-x-generic-symbolic")
        status_empty.set_title(_("No hay pistas de audio"))
        status_empty.set_description(_("Usa el botón '+' superior para agregar archivos"))
        status_empty.set_vexpand(True)
        status_empty.add_css_class("compact")
        status_empty.add_css_class("empty-status")

        lbl_nota = Gtk.Label(
            label=_("Se recomienda FLAC o WAV sin pérdidas.\nLos archivos comprimidos (MP3, OGG, M4A)\nno mejorarán su calidad original.")
        )
        lbl_nota.set_wrap(True)
        lbl_nota.set_justify(Gtk.Justification.CENTER)
        lbl_nota.set_halign(Gtk.Align.CENTER)
        lbl_nota.set_xalign(0.5)
        lbl_nota.add_css_class("empty-note")
        status_empty.set_child(lbl_nota)

        self.list_audio_files.set_vexpand(True)
        self.list_audio_files.set_placeholder(status_empty)

        # Escapar '&' en el título del Grupo 3 para todos los idiomas
        self.group_ajustes.set_title(
            GLib.markup_escape_text(_("3. Ajustes de DVD y Audio"))
        )

        self.actualizar_subtitulo_tv()
        self.on_formato_audio_changed(None, None)
        self.on_tipo_dvd_changed(None, None)
        self.on_tipo_salida_changed(None, None)
        self.actualizar_lista_audio()
        self.validar_requisitos_dvd()

    def _actualizar_geometria_16x9(self):
        win_w = self.get_width()
        win_h = self.get_height()
        if win_w <= 100 or win_h <= 100:
            return False

        if win_w < 1921:
            # MODO 2 COLUMNAS: el ancho de columna manda la altura 16:9
            self.col_audio.set_size_request(400, -1)
            self.group_ajustes.set_size_request(400, -1)
            self.group_portada.set_vexpand(False)
            self.card_portada.set_vexpand(False)
            self.box_preview.set_vexpand(False)

            pw = self.box_preview.get_width()
            if pw > 100:
                target_h = int(round(pw * 9.0 / 16.0))
                if target_h != self.box_preview.get_size_request()[1]:
                    self.box_preview.set_size_request(-1, target_h)
        else:
            # MODO 3 COLUMNAS ULTRA-WIDE: el alto de la ventana manda el ancho 16:9
            root_w = self.box_contenedor_raiz.get_width()
            root_h = self.box_contenedor_raiz.get_height()
            if root_w <= 100 or root_h <= 100:
                return False

            gp_h = self.group_portada.get_height()
            bp_h = self.box_preview.get_height()
            overhead = (gp_h - bp_h) if (gp_h > bp_h and bp_h > 50) else 102

            avail_h = max(200, root_h - overhead)
            ideal_center_w = int(round(avail_h * 16.0 / 9.0))
            avail_total_w = root_w - 24

            side_w = (avail_total_w - ideal_center_w) // 2
            min_side_w = 408

            if side_w >= min_side_w:
                self.group_portada.set_vexpand(True)
                self.card_portada.set_vexpand(True)
                self.box_preview.set_vexpand(True)
                self.box_preview.set_size_request(-1, 160)

                if side_w != self.col_audio.get_size_request()[0]:
                    self.col_audio.set_size_request(side_w, -1)
                    self.group_ajustes.set_size_request(side_w, -1)
            else:
                side_w = min_side_w
                max_center_w = avail_total_w - (side_w * 2)
                capped_h = int(round(max_center_w * 9.0 / 16.0))

                self.group_portada.set_vexpand(False)
                self.card_portada.set_vexpand(False)
                self.box_preview.set_vexpand(False)

                if side_w != self.col_audio.get_size_request()[0]:
                    self.col_audio.set_size_request(side_w, -1)
                    self.group_ajustes.set_size_request(side_w, -1)
                if capped_h != self.box_preview.get_size_request()[1]:
                    self.box_preview.set_size_request(-1, capped_h)

        return False

    def _on_frame_tick(self, widget, frame_clock):
        dims = (self.get_width(), self.get_height())
        if dims != self._last_win_dims:
            self._last_win_dims = dims
            self._actualizar_geometria_16x9()
        return True

    def _actualizar_geometria_16x9(self):
        win_w = self.get_width()
        win_h = self.get_height()
        if win_w <= 100 or win_h <= 100:
            return

        if win_w < 1921:
            # MODO 2 COLUMNAS: calcular directo desde win_w antes de dibujar
            self.col_audio.set_size_request(400, -1)
            self.group_ajustes.set_size_request(400, -1)
            self.group_portada.set_vexpand(False)
            self.card_portada.set_vexpand(False)
            self.box_preview.set_vexpand(False)

            col_w = (win_w - 36) / 2.0  # 24px márgenes + 12px espacio central
            if col_w > 100:
                target_h = int(round(col_w * 9.0 / 16.0))
                if target_h != self.box_preview.get_size_request()[1]:
                    self.box_preview.set_size_request(-1, target_h)
        else:
            # MODO 3 COLUMNAS ULTRA-WIDE: el alto disponible manda el ancho 16:9
            root_w = win_w - 24
            curr_root_h = self.box_contenedor_raiz.get_height()
            header_h = (win_h - curr_root_h - 24) if curr_root_h > 100 else 47
            root_h = max(200, win_h - header_h - 24)

            gp_h = self.group_portada.get_height()
            bp_h = self.box_preview.get_height()
            overhead = (gp_h - bp_h) if (gp_h > bp_h and bp_h > 50) else 102

            avail_h = max(200, root_h - overhead)
            ideal_center_w = int(round(avail_h * 16.0 / 9.0))
            avail_total_w = root_w - 24

            side_w = (avail_total_w - ideal_center_w) // 2
            min_side_w = 408

            if side_w >= min_side_w:
                self.group_portada.set_vexpand(True)
                self.card_portada.set_vexpand(True)
                self.box_preview.set_vexpand(True)
                self.box_preview.set_size_request(-1, 160)

                if side_w != self.col_audio.get_size_request()[0]:
                    self.col_audio.set_size_request(side_w, -1)
                    self.group_ajustes.set_size_request(side_w, -1)
            else:
                side_w = min_side_w
                max_center_w = avail_total_w - (side_w * 2)
                capped_h = int(round(max_center_w * 9.0 / 16.0))

                self.group_portada.set_vexpand(False)
                self.card_portada.set_vexpand(False)
                self.box_preview.set_vexpand(False)

                if side_w != self.col_audio.get_size_request()[0]:
                    self.col_audio.set_size_request(side_w, -1)
                    self.group_ajustes.set_size_request(side_w, -1)
                if capped_h != self.box_preview.get_size_request()[1]:
                    self.box_preview.set_size_request(-1, capped_h)

    def set_audio_format_by_index(self, index):
        if self.combo_formato_audio.get_selected() != index:
            self.combo_formato_audio.set_selected(index)

    def setup_window_actions(self):
        action_add_audio = Gio.SimpleAction.new("add-audio", None)
        action_add_audio.connect(
            "activate", lambda a, p: self.on_add_audio_clicked(None)
        )
        self.add_action(action_add_audio)

        action_cover = Gio.SimpleAction.new("select-cover", None)
        action_cover.connect(
            "activate", lambda a, p: self.on_select_cover_clicked(None)
        )
        self.add_action(action_cover)

        action_output = Gio.SimpleAction.new("select-output", None)
        action_output.connect(
            "activate", lambda a, p: self.on_select_output_clicked(None)
        )
        self.add_action(action_output)

        action_generate = Gio.SimpleAction.new("generate-dvd", None)
        action_generate.connect(
            "activate", lambda a, p: self.on_generar_clicked(None)
        )
        self.add_action(action_generate)

        action_help_overlay = Gio.SimpleAction.new("show-help-overlay", None)
        action_help_overlay.connect("activate", self.on_show_help_overlay)
        self.add_action(action_help_overlay)

    def on_show_help_overlay(self, action, param):
        try:
            builder = Gtk.Builder.new_from_resource(
                "/io/github/marcopcabrera/hifidvdmaker/shortcuts-dialog.ui"
            )
            shortcuts_win = builder.get_object("help_overlay")
            if shortcuts_win:
                shortcuts_win.set_title(_("Atajos de teclado"))
                shortcuts_win.set_transient_for(self)
                shortcuts_win.present()
        except Exception as e:
            print(f"Error al cargar shortcuts-dialog.ui: {e}")

    def on_tipo_salida_changed(self, combo, pspec):
        self.output_path = None
        self.row_destino.set_subtitle(_("No seleccionada"))
        self.validar_requisitos_dvd()

    def calcular_tamano_estimado_mb(self, duracion_total_segundos):
        if duracion_total_segundos <= 0:
            return 0.0

        es_ac3 = self.combo_formato_audio.get_selected() == 1
        bitrate_audio_kbps = 448.0 if es_ac3 else 1536.0
        bitrate_video_kbps = 2000.0

        bitrate_total_kbps = bitrate_audio_kbps + bitrate_video_kbps
        mb_por_segundo = bitrate_total_kbps / 8192.0
        estimado = (duracion_total_segundos * mb_por_segundo) * 1.02

        return round(estimado, 1)

    def obtener_estado_disco(self):
        duracion_total = sum(
            item.get("duration", 0) for item in self.audio_files
        )
        es_dvd9 = self.combo_tipo_dvd.get_selected() == 1

        limite_mb = 8000.0 if es_dvd9 else 4390.0
        estimado_mb = (
            self.calcular_tamano_estimado_mb(duracion_total)
            if len(self.audio_files) > 0
            else 0.0
        )
        porcentaje = (estimado_mb / limite_mb) * 100 if limite_mb > 0 else 0
        excedido = estimado_mb > limite_mb

        return (
            estimado_mb,
            limite_mb,
            porcentaje,
            excedido,
            duracion_total,
            es_dvd9,
        )

    def validar_requisitos_dvd(self):
        estimado_mb, limite_mb, porcentaje, excedido, _, _ = (
            self.obtener_estado_disco()
        )

        tiene_audio = len(self.audio_files) > 0
        tiene_portada = self.cover_path is not None and os.path.exists(
            self.cover_path
        )
        destino_valido = self.output_path is not None

        se_puede_generar = (
            tiene_audio and tiene_portada and destino_valido and not excedido
        )
        self.btn_generar.set_sensitive(se_puede_generar)

    def actualizar_lista_audio(self):
        tiene_pistas = len(self.audio_files) > 0
        self.btn_clear_audio.set_visible(tiene_pistas)

        while row := self.list_audio_files.get_row_at_index(0):
            self.list_audio_files.remove(row)

        estimado_mb, limite_mb, porcentaje, excedido, duracion_total, es_dvd9 = (
            self.obtener_estado_disco()
        )

        fraccion = (
            min(estimado_mb / limite_mb, 1.0) if limite_mb > 0 else 0.0
        )
        self.progress_espacio.set_fraction(fraccion)

        peso_str = (
            f"{estimado_mb / 1024:.2f} GB"
            if estimado_mb >= 1000
            else f"{estimado_mb:.0f} MB"
        )
        limite_str = (
            f"{limite_mb / 1024:.1f} GB"
            if limite_mb >= 1000
            else f"{limite_mb:.0f} MB"
        )

        horas = duracion_total // 3600
        minutos = (duracion_total % 3600) // 60
        segundos = duracion_total % 60
        tiempo_str = (
            f"{horas:02d}:{minutos:02d}:{segundos:02d}"
            if horas > 0
            else f"{minutos:02d}:{segundos:02d}"
        )

        parent = self.progress_espacio.get_parent()
        while parent and not isinstance(parent, Adw.ActionRow):
            parent = parent.get_parent()

        if parent:
            porcentaje_str = f"{porcentaje:.1f}"

            if excedido:
                sub_texto = _("{peso} / {limite} ({porcentaje}%) — ⚠️ Excede la capacidad!").format(
                    peso=peso_str, limite=limite_str, porcentaje=porcentaje_str
                )
                parent.set_subtitle(sub_texto)
                parent.add_css_class("error")
            else:
                parent.remove_css_class("error")
                sub_texto = _("{peso} / {limite} ({porcentaje}%) — Duración: {tiempo}").format(
                    peso=peso_str, limite=limite_str, porcentaje=porcentaje_str, tiempo=tiempo_str
                )
                parent.set_subtitle(sub_texto)

        if not self.audio_files:
            return

        total_pistas = len(self.audio_files)
        for index, item in enumerate(self.audio_files, start=1):
            row = Adw.ActionRow()
            nombre_archivo = os.path.basename(item["path"])

            titulo_bruto = f"{index}. {nombre_archivo}"
            row.set_title(GLib.markup_escape_text(titulo_bruto))
            row.set_title_lines(1)

            es_ac3 = self.combo_formato_audio.get_selected() == 1
            spec = item.get("spec_str", "")

            if es_ac3:
                destino_str = "AC3 448 kbps"
                texto_conv = f"{spec} → {destino_str}" if spec else destino_str
                conv_markup = f"<span foreground='#62a0ea' weight='bold'>{GLib.markup_escape_text(texto_conv)}</span>"
            else:
                es_nativo = (
                    item.get("sample_rate") == 48000
                    and item.get("depth") == 16
                    and item.get("ext") in ["FLAC", "WAV", "AIFF"]
                )
                if es_nativo:
                    texto_conv = f"{spec} ({_('Nativo')})"
                    conv_markup = f"<span foreground='#57e389' weight='bold'>{GLib.markup_escape_text(texto_conv)}</span>"
                else:
                    destino_str = "48 kHz / 16-bit"
                    texto_conv = f"{spec} → {destino_str}" if spec else destino_str
                    conv_markup = f"<span foreground='#62a0ea' weight='bold'>{GLib.markup_escape_text(texto_conv)}</span>"

            meta_text = item.get("meta_text", "")
            if meta_text:
                linea_1 = f"<span alpha='60%'>{GLib.markup_escape_text(meta_text)}</span>"
                row.set_subtitle(f"{linea_1}\n{conv_markup}")
                row.set_subtitle_lines(2)
            else:
                row.set_subtitle(conv_markup)
                row.set_subtitle_lines(1)

            if index < total_pistas:
                row.add_css_class("row-divider")

            icon_drag = Gtk.Image.new_from_icon_name("list-drag-handle-symbolic")
            icon_drag.set_pixel_size(16)
            icon_drag.add_css_class("dim-label")
            row.add_prefix(icon_drag)

            box_info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            box_info.set_valign(Gtk.Align.CENTER)
            box_info.set_halign(Gtk.Align.CENTER)
            box_info.set_margin_end(6)

            lbl_badge = Gtk.Label(label=item["ext"])
            lbl_badge.set_halign(Gtk.Align.CENTER)
            lbl_badge.add_css_class("format-badge")
            box_info.append(lbl_badge)

            lbl_dur = Gtk.Label(label=item.get("duration_str", "00:00"))
            lbl_dur.set_halign(Gtk.Align.CENTER)
            lbl_dur.add_css_class("dim-label")
            lbl_dur.add_css_class("caption")
            box_info.append(lbl_dur)

            row.add_suffix(box_info)

            btn_remove = Gtk.Button.new_from_icon_name("user-trash-symbolic")
            btn_remove.set_valign(Gtk.Align.CENTER)
            btn_remove.add_css_class("flat")
            btn_remove.add_css_class("circular")
            btn_remove.add_css_class("destructive-action")
            btn_remove.connect(
                "clicked", self.on_remove_audio_clicked, item["path"]
            )
            row.add_suffix(btn_remove)

            row.set_cursor(Gdk.Cursor.new_from_name("grab", None))

            drag_source = Gtk.DragSource.new()
            drag_source.set_actions(Gdk.DragAction.MOVE)
            drag_source.connect("prepare", self._on_drag_prepare, index - 1)

            def _on_drag_begin(ds, drag, r=row):
                r.set_cursor(Gdk.Cursor.new_from_name("grabbing", None))

            def _on_drag_end(ds, drag, delete, r=row):
                r.set_cursor(Gdk.Cursor.new_from_name("grab", None))

            drag_source.connect("drag-begin", _on_drag_begin)
            drag_source.connect("drag-end", _on_drag_end)
            row.add_controller(drag_source)

            drop_target = Gtk.DropTarget.new(int, Gdk.DragAction.MOVE)
            drop_target.connect("drop", self._on_drop, index - 1)
            row.add_controller(drop_target)

            self.list_audio_files.append(row)

    def _on_drag_prepare(self, drag_source, x, y, src_index):
        value = GObject.Value(int, src_index)
        return Gdk.ContentProvider.new_for_value(value)

    def _on_drop(self, drop_target, value, x, y, dest_index):
        src_index = value
        if src_index == dest_index or src_index is None:
            return False

        item = self.audio_files.pop(src_index)
        self.audio_files.insert(dest_index, item)

        self.actualizar_lista_audio()
        return True

    def setup_drag_and_drop(self):
        drop_audio = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop_audio.connect(
            "enter",
            lambda t, x, y: (
                self.list_audio_files.add_css_class("drop-highlight"),
                Gdk.DragAction.COPY,
            )[1],
        )
        drop_audio.connect(
            "leave",
            lambda t: self.list_audio_files.remove_css_class("drop-highlight"),
        )
        drop_audio.connect("drop", self._on_audio_files_dropped)
        self.list_audio_files.add_controller(drop_audio)

        drop_cover = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop_cover.connect(
            "enter",
            lambda t, x, y: (
                self.preview_stack.add_css_class("drop-highlight"),
                Gdk.DragAction.COPY,
            )[1],
        )
        drop_cover.connect(
            "leave",
            lambda t: self.preview_stack.remove_css_class("drop-highlight"),
        )
        drop_cover.connect("drop", self._on_cover_file_dropped)
        self.preview_stack.add_controller(drop_cover)

    def _obtener_rutas_drop(self, value):
        if isinstance(value, Gdk.FileList):
            return [f.get_path() for f in value.get_files() if f.get_path()]
        if isinstance(value, Gio.File) and value.get_path():
            return [value.get_path()]
        return []

    def _on_audio_files_dropped(self, drop_target, value, x, y):
        self.list_audio_files.remove_css_class("drop-highlight")
        rutas = self._obtener_rutas_drop(value)
        if not rutas:
            return False

        extensiones_validas = {".wav", ".flac", ".mp3", ".ogg", ".m4a"}

        def clave_natural(texto):
            return [
                int(t) if t.isdigit() else t.lower()
                for t in re.split(r"(\d+)", texto)
            ]

        archivos_encontrados = []
        for ruta in sorted(rutas, key=clave_natural):
            if os.path.isdir(ruta):
                for raiz, dirs, files in os.walk(ruta):
                    dirs.sort(key=clave_natural)
                    for nombre in sorted(files, key=clave_natural):
                        ext = os.path.splitext(nombre)[1].lower()
                        if ext in extensiones_validas:
                            archivos_encontrados.append(
                                os.path.join(raiz, nombre)
                            )
            elif os.path.isfile(ruta):
                ext = os.path.splitext(ruta)[1].lower()
                if ext in extensiones_validas:
                    archivos_encontrados.append(ruta)

        if not archivos_encontrados:
            return False

        for file_path in archivos_encontrados:
            info_audio = self.obtener_info_audio(file_path)
            self.audio_files.append(info_audio)

        self.actualizar_lista_audio()
        self.validar_requisitos_dvd()
        return True

    def _on_cover_file_dropped(self, drop_target, value, x, y):
        self.preview_stack.remove_css_class("drop-highlight")
        rutas = self._obtener_rutas_drop(value)
        if not rutas:
            return False

        extensiones_img = {".png", ".jpg", ".jpeg", ".webp"}
        for ruta in rutas:
            if os.path.isfile(ruta):
                ext = os.path.splitext(ruta)[1].lower()
                if ext in extensiones_img:
                    self.cover_path = ruta
                    self.generar_preview_tv(self.cover_path)
                    self.validar_requisitos_dvd()
                    return True

        return False

    def on_clear_audio_clicked(self, button):
        dialog = Adw.MessageDialog(
            transient_for=self,
            heading=_("¿Eliminar todas las pistas?"),
            body=_("Se quitarán todas las canciones añadidas a la lista del proyecto."),
        )
        dialog.add_response("cancel", _("Cancelar"))
        dialog.add_response("clear", _("Eliminar todas"))
        dialog.set_response_appearance("clear", Adw.ResponseAppearance.DESTRUCTIVE)

        def on_response(d, response):
            d.destroy()
            if response == "clear":
                self.audio_files.clear()
                self.actualizar_lista_audio()
                self.validar_requisitos_dvd()

        dialog.connect("response", on_response)
        dialog.present()

    def on_remove_cover_clicked(self, button):
        self.cover_path = None
        self.row_portada.set_subtitle(_("No seleccionada"))
        self.row_portada.set_tooltip_text(None)
        if hasattr(self, "preview_stack") and self.preview_stack:
            self.preview_stack.set_visible_child_name("empty")
        self.validar_requisitos_dvd()

    def generar_preview_tv(self, input_path):
        try:
            import subprocess

            # Obtener dimensiones reales con ffprobe (sin depender de glycin)
            ancho, alto = 1024, 576
            probe = subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-select_streams",
                    "v:0",
                    "-show_entries",
                    "stream=width,height",
                    "-of",
                    "csv=p=0:s=x",
                    input_path,
                ],
                capture_output=True,
                text=True,
            )
            if probe.returncode == 0 and "x" in probe.stdout:
                w_str, h_str = probe.stdout.strip().splitlines()[0].split("x")
                ancho, alto = int(w_str), int(h_str)

            ratio = ancho / alto if alto > 0 else (16.0 / 9.0)

            if 1.70 <= ratio <= 1.85:
                vf = "scale=1024:576:flags=lanczos"
                estado_str = _("16:9 Ajuste perfecto")
            elif ratio > 1.85:
                vf = "scale=-1:576:flags=lanczos,crop=1024:576:(iw-1024)/2:0"
                estado_str = _("Ajustado a la pantalla")
            else:
                vf = "scale=1024:576:force_original_aspect_ratio=decrease:flags=lanczos,pad=1024:576:(ow-iw)/2:(oh-ih)/2:black"
                estado_str = _("Ajustado a la pantalla")

            temp_dir = tempfile.gettempdir()
            self.temp_preview_path = os.path.join(
                temp_dir, "hifi_dvd_preview.png"
            )

            res = subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-nostdin",
                    "-i",
                    input_path,
                    "-vf",
                    vf,
                    "-frames:v",
                    "1",
                    self.temp_preview_path,
                ],
                capture_output=True,
                text=True,
            )
            if res.returncode != 0:
                raise RuntimeError(res.stderr.strip())

            # Cargar el PNG nativamente con GTK4 (evita GdkPixbuf/glycin)
            texture = Gdk.Texture.new_from_filename(self.temp_preview_path)

            self.img_preview.set_visible(True)

            if isinstance(self.img_preview, Gtk.Picture):
                self.img_preview.set_can_shrink(True)
                if hasattr(Gtk, "ContentFit"):
                    self.img_preview.set_content_fit(Gtk.ContentFit.COVER)
                self.img_preview.set_paintable(texture)
            elif isinstance(self.img_preview, Gtk.Image):
                self.img_preview.set_from_paintable(texture)
            else:
                if hasattr(self.img_preview, "set_paintable"):
                    self.img_preview.set_paintable(texture)
                elif hasattr(self.img_preview, "set_from_paintable"):
                    self.img_preview.set_from_paintable(texture)

            if hasattr(self, "preview_stack") and self.preview_stack:
                self.preview_stack.set_visible_child_name("picture")

            self.row_portada.set_subtitle(self._formatear_ruta_amigable(input_path))
            self.row_portada.set_tooltip_text(f"{ancho}×{alto} px • {estado_str}")

        except Exception as e:
            import traceback
            traceback.print_exc()
            print(f"Error generando preview: {e}")
            self.row_portada.set_subtitle(self._formatear_ruta_amigable(input_path))

    def _aplicar_carpeta_inicial_dialogo(self, dialog):
        if self.settings.get_boolean("remember-location"):
            last_folder = self.settings.get_string("last-folder")
            if (
                last_folder
                and not last_folder.startswith("/run/user/")
                and os.path.exists(last_folder)
            ):
                folder_file = Gio.File.new_for_path(last_folder)
                dialog.set_initial_folder(folder_file)

    def _guardar_carpeta_seleccionada(self, file_or_folder):
        if self.settings.get_boolean("remember-location") and file_or_folder:
            path = file_or_folder.get_path()
            if path and not path.startswith("/run/user/"):
                folder_path = (
                    path if os.path.isdir(path) else os.path.dirname(path)
                )
                self.settings.set_string("last-folder", folder_path)

    def _formatear_ruta_amigable(self, path):
        if not path:
            return _("No seleccionada")
        return f"~/{os.path.basename(path)}"

    def on_select_cover_clicked(self, button):
        dialog = Gtk.FileDialog()
        dialog.set_title(
            _("Seleccionar Portada para el DVD (Recomendado 1024×576)")
        )
        dialog.set_accept_label(_("Seleccionar"))
        self._aplicar_carpeta_inicial_dialogo(dialog)

        filter_img = Gtk.FileFilter()
        filter_img.set_name(_("Imágenes (*.png, *.jpg, *.jpeg, *.webp)"))
        for mime in ["image/jpeg", "image/png", "image/webp"]:
            filter_img.add_mime_type(mime)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(filter_img)
        dialog.set_filters(filters)
        dialog.open(self, None, self.on_cover_file_selected)

    def on_cover_file_selected(self, dialog, result):
        try:
            file = dialog.open_finish(result)
            if file:
                self._guardar_carpeta_seleccionada(file)
                self.cover_path = file.get_path()
                self.generar_preview_tv(self.cover_path)
                self.validar_requisitos_dvd()
        except GLib.Error:
            pass

    def on_add_audio_clicked(self, button):
        dialog = Gtk.FileDialog()
        dialog.set_title(_("Seleccionar archivos de audio"))
        self._aplicar_carpeta_inicial_dialogo(dialog)
        dialog.set_accept_label(_("Añadir"))

        filter_audio = Gtk.FileFilter()
        filter_audio.set_name(
            _("Archivos de audio (*.wav, *.flac, *.mp3, *.ogg, *.m4a)")
        )
        for mime in [
            "audio/x-wav",
            "audio/flac",
            "audio/mpeg",
            "audio/ogg",
            "audio/mp4",
        ]:
            filter_audio.add_mime_type(mime)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(filter_audio)
        dialog.set_filters(filters)
        dialog.open_multiple(self, None, self.on_audio_files_selected)

    def on_audio_files_selected(self, dialog, result):
        try:
            files = dialog.open_multiple_finish(result)
            if files and files.get_n_items() > 0:
                self._guardar_carpeta_seleccionada(files.get_item(0))
                for i in range(files.get_n_items()):
                    file_path = files.get_item(i).get_path()
                    if file_path:
                        info_audio = self.obtener_info_audio(file_path)
                        self.audio_files.append(info_audio)

                self.actualizar_lista_audio()
                self.validar_requisitos_dvd()
        except GLib.Error:
            pass

    def on_remove_audio_clicked(self, button, path):
        self.audio_files = [
            item for item in self.audio_files if item["path"] != path
        ]
        self.actualizar_lista_audio()
        self.validar_requisitos_dvd()

    def obtener_info_audio(self, path):
        ext = os.path.splitext(path)[1].upper().replace(".", "") or "AUDIO"
        uri = Gst.filename_to_uri(path)
        discoverer = GstPbutils.Discoverer.new(Gst.SECOND * 2)
        total_segundos = 0
        artista = None
        album = None
        sample_rate = 0
        depth = 0
        bitrate = 0

        try:
            info = discoverer.discover_uri(uri)
            duration_ns = info.get_duration()
            if duration_ns > 0:
                total_segundos = duration_ns // Gst.SECOND

            tags = info.get_tags()
            if tags:
                success, val = tags.get_string(Gst.TAG_ARTIST)
                if success and val:
                    artista = val

                success, val = tags.get_string(Gst.TAG_ALBUM)
                if success and val:
                    album = val

            audio_streams = info.get_audio_streams()
            if audio_streams:
                stream = audio_streams[0]
                sample_rate = stream.get_sample_rate()
                depth = stream.get_depth()
                bitrate = stream.get_bitrate()
        except Exception:
            pass

        minutos = (total_segundos % 3600) // 60
        segundos = total_segundos % 60
        horas = total_segundos // 3600
        tiempo_fmt = (
            f"{horas:02d}:{minutos:02d}:{segundos:02d}"
            if horas > 0
            else f"{minutos:02d}:{segundos:02d}"
        )

        partes = []
        if artista:
            partes.append(artista)
        if album:
            partes.append(album)

        texto_metadatos = " - ".join(partes)
        meta_line = f"{texto_metadatos} • {tiempo_fmt}" if texto_metadatos else tiempo_fmt

        sr_str = f"{sample_rate / 1000.0:g} kHz" if sample_rate > 0 else ""

        if ext in ["FLAC", "WAV", "AIFF", "ALAC"] and depth > 0 and sr_str:
            spec_str = f"{sr_str} / {depth}-bit"
        elif bitrate > 0 and sr_str:
            spec_str = f"{sr_str} / {bitrate // 1000} kbps"
        elif depth > 0 and sr_str:
            spec_str = f"{sr_str} / {depth}-bit"
        else:
            spec_str = sr_str

        return {
            "path": path,
            "duration": total_segundos,
            "duration_str": tiempo_fmt,
            "meta_text": texto_metadatos,
            "meta_line": meta_line,
            "ext": ext,
            "sample_rate": sample_rate,
            "depth": depth,
            "spec_str": spec_str,
        }

    def on_sistema_tv_changed(self, combo, pspec):
        self.actualizar_subtitulo_tv()

    def on_formato_audio_changed(self, combo, pspec):
        selected = self.combo_formato_audio.get_selected()
        if selected == 0:
            self.combo_formato_audio.set_subtitle(_("LPCM • 48 kHz / 16-bit"))
        else:
            self.combo_formato_audio.set_subtitle(
                _("AC3 • 448 kbps (Estándar DVD)")
            )

        val_str = "ac3" if selected == 1 else "pcm"
        self.settings.set_string("audio-format", val_str)

        self.actualizar_lista_audio()
        self.validar_requisitos_dvd()

    def on_tipo_dvd_changed(self, combo, pspec):
        if self.combo_tipo_dvd.get_selected() == 0:
            self.combo_tipo_dvd.set_subtitle(_("4.7 GB / Capa simple"))
        else:
            self.combo_tipo_dvd.set_subtitle(_("8.5 GB / Doble capa"))

        self.actualizar_lista_audio()
        self.validar_requisitos_dvd()

    def actualizar_subtitulo_tv(self):
        if self.combo_sistema_tv.get_selected() == 0:
            self.combo_sistema_tv.set_subtitle(_("PAL (25 fps / 720x576)"))
        else:
            self.combo_sistema_tv.set_subtitle(_("NTSC (29.97 fps / 720x480)"))

    def on_select_output_clicked(self, button):
        dialog = Gtk.FileDialog()
        self._aplicar_carpeta_inicial_dialogo(dialog)

        if self.combo_tipo_salida.get_selected() == 0:
            dialog.set_title(_("Guardar Imagen ISO"))
            dialog.set_accept_label(_("Guardar"))
            dialog.set_initial_name("dvd_audio.iso")

            filter_iso = Gtk.FileFilter()
            filter_iso.set_name(_("Archivos de imagen ISO (*.iso)"))
            filter_iso.add_pattern("*.iso")
            filter_iso.add_mime_type("application/x-cd-image")
            filter_iso.add_mime_type("application/x-iso9660-image")

            filters = Gio.ListStore.new(Gtk.FileFilter)
            filters.append(filter_iso)

            dialog.set_filters(filters)
            dialog.set_default_filter(filter_iso)

            dialog.save(self, None, self.on_output_file_selected)
        else:
            dialog.set_title(_("Seleccionar Carpeta de Salida"))
            dialog.set_accept_label(_("Seleccionar"))
            dialog.select_folder(self, None, self.on_output_file_selected)

    def on_output_file_selected(self, dialog, result):
        try:
            file = (
                dialog.save_finish(result)
                if self.combo_tipo_salida.get_selected() == 0
                else dialog.select_folder_finish(result)
            )
            if file:
                self._guardar_carpeta_seleccionada(file)
                self.output_path = file.get_path()
                self.row_destino.set_subtitle(self._formatear_ruta_amigable(self.output_path))
                self.validar_requisitos_dvd()
        except GLib.Error:
            pass

    def _crear_ventana_progreso(self):
        self._cancelando = False
        self.progreso_win = Gtk.Window(transient_for=self)
        self.progreso_win.set_title(_("Generando DVD..."))
        self.progreso_win.set_default_size(420, 210)
        self.progreso_win.set_modal(True)
        self.progreso_win.set_resizable(False)
        self.progreso_win.set_deletable(False)

        self.progreso_win.connect(
            "close-request", self._on_progreso_close_request
        )

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        box.set_margin_top(24)
        box.set_margin_bottom(24)
        box.set_margin_start(24)
        box.set_margin_end(24)
        self.progreso_win.set_child(box)

        self.lbl_progreso_estado = Gtk.Label(label=_("Iniciando proceso..."))
        self.lbl_progreso_estado.set_xalign(0.0)
        box.append(self.lbl_progreso_estado)

        self.barra_progreso_modal = Gtk.ProgressBar()
        self.barra_progreso_modal.set_show_text(True)
        self.barra_progreso_modal.set_text("0%")
        box.append(self.barra_progreso_modal)

        self.btn_cancelar_proceso = Gtk.Button(label=_("Cancelar"))
        self.btn_cancelar_proceso.add_css_class("destructive-action")
        self.btn_cancelar_proceso.set_halign(Gtk.Align.CENTER)
        self.btn_cancelar_proceso.connect(
            "clicked", self.on_cancelar_proceso_clicked
        )
        box.append(self.btn_cancelar_proceso)

        self._progreso_actual_visual = 0.0
        self._progreso_objetivo = 0.0
        self._mensaje_actual = _("Iniciando proceso...")

        self._timeout_animacion = GLib.timeout_add(30, self._animar_barra_paso)
        self.progreso_win.present()

    def _on_progreso_close_request(self, window):
        if not getattr(self, "_cancelando", False):
            self.on_cancelar_proceso_clicked(None)
        return True

    def on_cancelar_proceso_clicked(self, button):
        if getattr(self, "_cancelando", False):
            return

        if hasattr(self, "btn_cancelar_proceso") and self.btn_cancelar_proceso:
            self.btn_cancelar_proceso.set_sensitive(False)

        dialog = Adw.MessageDialog(
            transient_for=self.progreso_win,
            heading=_("¿Cancelar proceso?"),
            body=_("Se detendrá la creación del DVD y se eliminarán los archivos temporales generados."),
        )
        dialog.add_response("no", _("Continuar"))
        dialog.add_response("yes", _("Sí, cancelar"))
        dialog.set_response_appearance("yes", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", self.on_confirmacion_cancelar_response)
        dialog.present()

    def on_confirmacion_cancelar_response(self, dialog, response):
        dialog.destroy()
        if response == "yes":
            self._cancelando = True
            if hasattr(self, "lbl_progreso_estado") and self.lbl_progreso_estado:
                self.lbl_progreso_estado.set_label(_("Cancelando y limpiando..."))

            threading.Thread(target=self.detener_proceso_y_limpiar, daemon=True).start()
        else:
            if hasattr(self, "btn_cancelar_proceso") and self.btn_cancelar_proceso:
                self.btn_cancelar_proceso.set_sensitive(True)

    def detener_proceso_y_limpiar(self):
        if hasattr(self, "current_engine") and self.current_engine:
            if hasattr(self.current_engine, "cancel"):
                try:
                    self.current_engine.cancel()
                except Exception as e:
                    print(f"Error al cancelar motor: {e}")

        if self.output_path:
            output_real = os.path.expanduser(self.output_path)
            try:
                if os.path.isfile(output_real) and output_real.lower().endswith(".iso"):
                    os.remove(output_real)
            except Exception:
                pass

        posibles_rutas = [os.path.join(os.getcwd(), "DVD_FINAL")]
        if self.output_path:
            output_real = os.path.expanduser(self.output_path)
            base = output_real if os.path.isdir(output_real) else os.path.dirname(output_real)
            posibles_rutas.append(os.path.join(base, "DVD_FINAL"))

        for carpeta in posibles_rutas:
            try:
                if os.path.exists(carpeta) and os.path.isdir(carpeta):
                    shutil.rmtree(carpeta, ignore_errors=True)
            except Exception:
                pass

        def _restaurar_ui():
            self._cerrar_ventana_progreso()
            self.btn_generar.set_sensitive(True)
            self.btn_generar.set_label(_("Crear DVD"))
            return False

        GLib.idle_add(_restaurar_ui)

    def _animar_barra_paso(self):
        if not hasattr(self, "barra_progreso_modal") or not self.progreso_win:
            return False

        diff = self._progreso_objetivo - self._progreso_actual_visual
        if abs(diff) > 0.001:
            self._progreso_actual_visual += diff * 0.15
        else:
            self._progreso_actual_visual = self._progreso_objetivo

        fraccion = min(max(self._progreso_actual_visual, 0.0), 1.0)
        self.barra_progreso_modal.set_fraction(fraccion)
        self.barra_progreso_modal.set_text(f"{int(fraccion * 100)}%")
        self.lbl_progreso_estado.set_label(self._mensaje_actual)

        return True

    def _actualizar_progreso_modal(self, porcentaje, mensaje=""):
        if getattr(self, "_cancelando", False):
            return False

        if hasattr(self, "barra_progreso_modal") and self.progreso_win:
            try:
                self._progreso_objetivo = float(porcentaje)
            except (ValueError, TypeError):
                pass

            if mensaje:
                self._mensaje_actual = str(mensaje)

        return False

    def _cerrar_ventana_progreso(self):
        if hasattr(self, "_timeout_animacion"):
            GLib.source_remove(self._timeout_animacion)
            del self._timeout_animacion

        if hasattr(self, "progreso_win") and self.progreso_win:
            self.progreso_win.destroy()
            self.progreso_win = None
        return False

    def on_generar_clicked(self, button):
        if not self.btn_generar.get_sensitive():
            return

        self.btn_generar.set_sensitive(False)
        self.btn_generar.set_label(_("Procesando..."))

        GLib.idle_add(self._crear_ventana_progreso)

        tv_system = (
            "PAL" if self.combo_sistema_tv.get_selected() == 0 else "NTSC"
        )
        audio_format = (
            "ac3" if self.combo_formato_audio.get_selected() == 1 else "pcm"
        )
        normalize = self.switch_normalizar.get_active()
        is_iso = self.combo_tipo_salida.get_selected() == 0
        use_multithreading = self.settings.get_boolean("multithreading")
        tipo_dvd_str = "dvd9" if self.combo_tipo_dvd.get_selected() == 1 else "dvd5"

        output_path_real = (
            os.path.expanduser(self.output_path) if self.output_path else None
        )
        archivos_audio = [item["path"] for item in self.audio_files]

        def proceso_hilo():
            try:
                self.current_engine = DVDEngine(
                    tv_system=tv_system,
                    normalize_audio=normalize,
                    audio_format=audio_format,
                    multithreading=use_multithreading,
                    dvd_type=tipo_dvd_str,
                )
                portada = self.cover_path

                def callback_motor(porcentaje, mensaje):
                    GLib.idle_add(
                        self._actualizar_progreso_modal, porcentaje, mensaje
                    )

                self.current_engine.crear_dvd(
                    audio_files=archivos_audio,
                    cover_image_path=portada,
                    output_path=output_path_real,
                    is_iso=is_iso,
                    progress_callback=callback_motor,
                    app=self.get_application(),
                    window=self,
                )

                if not getattr(self, "_cancelando", False):
                    GLib.idle_add(self._on_proceso_finalizado, True, None)
            except ProcessCancelledError:
                print("Proceso cancelado correctamente.")
            except Exception as e:
                if not getattr(self, "_cancelando", False):
                    import traceback
                    traceback.print_exc()
                    GLib.idle_add(self._on_proceso_finalizado, False, str(e))

        threading.Thread(target=proceso_hilo, daemon=True).start()

    def _on_proceso_finalizado(self, exito, error_msg):
        if getattr(self, "_cancelando", False):
            return False

        GLib.idle_add(self._cerrar_ventana_progreso)

        self.btn_generar.set_sensitive(True)
        self.btn_generar.set_label(_("Crear DVD"))

        if self.settings.get_boolean("notify-on-complete") and not self.is_active():
            try:
                notif = Gio.Notification.new("HiFi DVD Maker")
                msg = _("El DVD fue generado correctamente.") if exito else f"{_('Error:')} {error_msg}"
                notif.set_body(msg)
                self.get_application().send_notification("dvd-created", notif)
            except Exception as e:
                print(f"Error al enviar notificación: {e}")

        mensaje_principal = _("Proceso Completado") if exito else _("Error en la Generación")
        mensaje_secundario = (
            _("El DVD fue generado correctamente.")
            if exito
            else f"{_('Ocurrió un error al procesar el DVD:')}\n{error_msg}"
        )

        dialog = Adw.MessageDialog(
            transient_for=self,
            heading=mensaje_principal,
            body=mensaje_secundario,
        )
        dialog.add_response("ok", _("Aceptar"))
        dialog.connect("response", lambda d, r: d.destroy())
        dialog.present()
        return False
