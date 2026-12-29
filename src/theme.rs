use eframe::egui::{self, Color32, CornerRadius, Margin, RichText, Stroke, Vec2};

#[allow(dead_code)]
#[derive(Clone, Copy)]
pub struct Palette {
    pub dark: bool,
    pub bg: Color32,
    pub card: Color32,
    pub card_alt: Color32,
    pub border: Color32,
    pub text: Color32,
    pub muted: Color32,
    pub indigo: Color32,
    pub violet: Color32,
    pub sky: Color32,
    pub emerald: Color32,
    pub amber: Color32,
    pub rose: Color32,
    pub pill_bg: Color32,
    pub pill_text: Color32,
    pub ok_bg: Color32,
    pub ok_text: Color32,
}

impl Palette {
    pub fn new(dark: bool) -> Self {
        if dark {
            Self {
                dark: true,
                bg: Color32::from_rgb(11, 17, 32),
                card: Color32::from_rgb(21, 30, 50),
                card_alt: Color32::from_rgb(30, 41, 66),
                border: Color32::from_rgb(44, 59, 88),
                text: Color32::from_rgb(241, 245, 249),
                muted: Color32::from_rgb(148, 163, 184),
                indigo: Color32::from_rgb(112, 108, 255),
                violet: Color32::from_rgb(156, 102, 255),
                sky: Color32::from_rgb(14, 165, 233),
                emerald: Color32::from_rgb(16, 185, 129),
                amber: Color32::from_rgb(245, 158, 11),
                rose: Color32::from_rgb(244, 63, 94),
                pill_bg: Color32::from_rgb(36, 48, 84),
                pill_text: Color32::from_rgb(165, 180, 252),
                ok_bg: Color32::from_rgb(14, 58, 46),
                ok_text: Color32::from_rgb(52, 211, 153),
            }
        } else {
            Self {
                dark: false,
                bg: Color32::from_rgb(245, 246, 251),
                card: Color32::WHITE,
                card_alt: Color32::from_rgb(248, 250, 252),
                border: Color32::from_rgb(226, 232, 240),
                text: Color32::from_rgb(15, 23, 42),
                muted: Color32::from_rgb(100, 116, 139),
                indigo: Color32::from_rgb(99, 102, 241),
                violet: Color32::from_rgb(139, 92, 246),
                sky: Color32::from_rgb(14, 165, 233),
                emerald: Color32::from_rgb(16, 185, 129),
                amber: Color32::from_rgb(245, 158, 11),
                rose: Color32::from_rgb(244, 63, 94),
                pill_bg: Color32::from_rgb(238, 242, 255),
                pill_text: Color32::from_rgb(79, 70, 229),
                ok_bg: Color32::from_rgb(220, 252, 231),
                ok_text: Color32::from_rgb(21, 128, 61),
            }
        }
    }
}

pub fn apply_theme(ctx: &egui::Context, dark: bool) {
    let p = Palette::new(dark);
    let mut visuals = if dark {
        egui::Visuals::dark()
    } else {
        egui::Visuals::light()
    };
    visuals.panel_fill = p.bg;
    visuals.window_fill = p.card;
    visuals.faint_bg_color = p.card_alt;
    visuals.extreme_bg_color = if dark { Color32::from_rgb(15, 23, 42) } else { Color32::from_rgb(241, 245, 249) };
    visuals.selection.bg_fill = p.indigo;
    visuals.selection.stroke = Stroke::new(1.0_f32, Color32::WHITE);

    visuals.widgets.noninteractive.bg_fill = p.card;
    visuals.widgets.noninteractive.bg_stroke = Stroke::new(1.0_f32, p.border);
    visuals.widgets.noninteractive.fg_stroke = Stroke::new(1.0_f32, p.text);
    visuals.widgets.noninteractive.corner_radius = CornerRadius::same(10);

    visuals.widgets.inactive.bg_fill = p.card;
    visuals.widgets.inactive.bg_stroke = Stroke::new(1.0_f32, p.border);
    visuals.widgets.inactive.fg_stroke = Stroke::new(1.0_f32, p.text);
    visuals.widgets.inactive.corner_radius = CornerRadius::same(10);

    visuals.widgets.hovered.bg_fill = p.pill_bg;
    visuals.widgets.hovered.bg_stroke = Stroke::new(1.0_f32, p.indigo);
    visuals.widgets.hovered.fg_stroke = Stroke::new(1.0_f32, p.text);
    visuals.widgets.hovered.corner_radius = CornerRadius::same(10);

    visuals.widgets.active.bg_fill = p.indigo;
    visuals.widgets.active.fg_stroke = Stroke::new(1.0_f32, Color32::WHITE);
    visuals.widgets.active.corner_radius = CornerRadius::same(10);

    ctx.set_visuals(visuals);

    let mut style = (*ctx.style()).clone();
    style.spacing.item_spacing = Vec2::new(8.0, 8.0);
    style.spacing.button_padding = Vec2::new(12.0, 6.0);
    style.spacing.interact_size.y = 30.0;
    ctx.set_style(style);
}

pub fn card_frame(p: &Palette) -> egui::Frame {
    egui::Frame::new()
        .fill(p.card)
        .stroke(Stroke::new(1.0_f32, p.border))
        .corner_radius(CornerRadius::same(14))
        .inner_margin(Margin::same(14))
}

#[allow(dead_code)]
pub fn tinted_badge(ui: &mut egui::Ui, label: &str, bg: Color32, fg: Color32) {
    egui::Frame::new()
        .fill(bg)
        .corner_radius(CornerRadius::same(20))
        .inner_margin(Margin::symmetric(10, 4))
        .show(ui, |ui| {
            ui.label(RichText::new(label).size(12.0).strong().color(fg));
        });
}

pub fn accent_btn(ui: &mut egui::Ui, label: &str, bg: Color32) -> egui::Response {
    ui.add(
        egui::Button::new(RichText::new(label).strong().color(Color32::WHITE))
            .fill(bg)
            .stroke(Stroke::NONE)
            .corner_radius(CornerRadius::same(10))
            .min_size(Vec2::new(0.0, 32.0)),
    )
}

#[allow(dead_code)]
pub fn nav_pill(ui: &mut egui::Ui, p: &Palette, active: bool, label: &str) -> egui::Response {
    let (bg, fg) = if active { (p.indigo, Color32::WHITE) } else { (Color32::TRANSPARENT, p.text) };
    ui.add(
        egui::Button::new(RichText::new(label).size(13.0).strong().color(fg))
            .fill(bg)
            .stroke(Stroke::NONE)
            .corner_radius(CornerRadius::same(20))
            .min_size(Vec2::new(0.0, 32.0)),
    )
}

pub fn stat_card(ui: &mut egui::Ui, p: &Palette, badge_bg: Color32, badge_fg: Color32, icon: &str, value: &str, label: &str) {
    egui::Frame::new()
        .fill(if p.dark { p.card_alt } else { badge_bg.linear_multiply(0.32) })
        .stroke(Stroke::new(1.0_f32, if p.dark { p.border } else { badge_bg }))
        .corner_radius(CornerRadius::same(14))
        .inner_margin(Margin::symmetric(14, 12))
        .show(ui, |ui| {
            ui.set_min_width(150.0);
            ui.horizontal(|ui| {
                egui::Frame::new()
                    .fill(badge_fg)
                    .corner_radius(CornerRadius::same(10))
                    .inner_margin(Margin::same(8))
                    .show(ui, |ui| {
                        ui.label(RichText::new(icon).size(16.0).strong().color(Color32::WHITE));
                    });
                ui.vertical(|ui| {
                    ui.label(RichText::new(value).size(20.0).strong().color(p.text));
                    ui.label(RichText::new(label).size(11.5).color(p.muted));
                });
            });
        });
}

pub fn header_bar(
    ui: &mut egui::Ui,
    p: &Palette,
    badge_text: &str,
    badge_color: Color32,
    title: &str,
    subtitle: &str,
    status: &str,
    dark: &mut bool,
) {
    card_frame(p).show(ui, |ui| {
        ui.horizontal(|ui| {
            egui::Frame::new()
                .fill(badge_color)
                .corner_radius(CornerRadius::same(12))
                .inner_margin(Margin::symmetric(10, 8))
                .show(ui, |ui| {
                    ui.label(RichText::new(badge_text).size(16.0).strong().color(Color32::WHITE));
                });
            ui.vertical(|ui| {
                ui.label(RichText::new(title).size(18.0).strong().color(p.text));
                ui.label(RichText::new(subtitle).size(12.0).color(p.muted));
            });
            ui.add_space(8.0);
            if is_process_elevated() { tinted_badge(ui, "ADMIN", p.pill_bg, p.pill_text); }
            egui::Frame::new()
                .fill(if status.to_ascii_lowercase().contains("err") || status.to_ascii_lowercase().contains("fail") || status.to_ascii_lowercase().contains("invalid") { Color32::from_rgb(254, 226, 226) } else { p.ok_bg })
                .corner_radius(egui::CornerRadius::same(20))
                .inner_margin(egui::Margin::symmetric(10, 4))
                .show(ui, |ui| {
                    ui.horizontal(|ui| {
                        let (r, _) = ui.allocate_exact_size(egui::vec2(8.0, 8.0), egui::Sense::hover());
                        ui.painter().circle_filled(r.center(), 3.5, p.ok_text);
                        ui.label(RichText::new(status).size(12.0).strong().color(if status.to_ascii_lowercase().contains("err") || status.to_ascii_lowercase().contains("fail") || status.to_ascii_lowercase().contains("invalid") { Color32::from_rgb(185, 28, 28) } else { p.ok_text }));
                    });
                });
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                let toggle = if *dark { "Light" } else { "Dark" };
                if ui
                    .add(
                        egui::Button::new(RichText::new(toggle).strong().color(p.text))
                            .fill(p.card_alt)
                            .stroke(Stroke::new(1.0_f32, p.border))
                            .corner_radius(CornerRadius::same(20)),
                    )
                    .clicked()
                {
                    *dark = !*dark;
                    apply_theme(ui.ctx(), *dark);
                }
            });
        });
    });
}


#[cfg(windows)]
fn is_process_elevated() -> bool {
    extern "system" {
        fn OpenProcessToken(proc_h: *mut std::ffi::c_void, access: u32, tok: *mut *mut std::ffi::c_void) -> i32;
        fn GetTokenInformation(tok: *mut std::ffi::c_void, cls: u32, info: *mut std::ffi::c_void, len: u32, ret: *mut u32) -> i32;
        fn CloseHandle(h: *mut std::ffi::c_void) -> i32;
        fn GetCurrentProcess() -> *mut std::ffi::c_void;
    }
    const TOKEN_QUERY: u32 = 0x0008;
    const TOKEN_ELEVATION: u32 = 20;
    unsafe {
        let mut tok: *mut std::ffi::c_void = std::ptr::null_mut();
        if OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &mut tok) == 0 {
            return false;
        }
        let mut elev: u32 = 0;
        let mut ret: u32 = 0;
        let ok = GetTokenInformation(tok, TOKEN_ELEVATION, (&mut elev as *mut u32).cast(), 4, &mut ret);
        let _ = CloseHandle(tok);
        ok != 0 && elev != 0
    }
}

#[cfg(not(windows))]
fn is_process_elevated() -> bool { false }
