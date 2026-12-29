#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod theme;

use chrono::Local;
use eframe::egui::{self, Color32, Margin, RichText, Stroke};
use std::collections::VecDeque;
#[cfg(windows)]
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::Command;
use std::sync::mpsc::{self, Receiver, Sender};
use std::thread;
use theme::{accent_btn, apply_theme, card_frame, header_bar, stat_card, Palette};

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

enum BgMsg {
    Devices(Result<Vec<(String, String)>, String>),
    Action { label: String, result: Result<String, String>, dialed: Option<String> },
}

fn app_dir() -> PathBuf {
    if let Ok(exe) = std::env::current_exe() {
        let mut cur = exe.parent();
        for _ in 0..4 {
            let Some(d) = cur else { break };
            if d.join("Cargo.toml").exists() {
                return d.to_path_buf();
            }
            cur = d.parent();
        }
    }
    std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."))
}

fn find_adb_bin() -> String {
    let bundled = app_dir().join("tools").join("scrcpy").join("adb.exe");
    if bundled.is_file() {
        bundled.to_string_lossy().into_owned()
    } else {
        "adb".to_string()
    }
}

fn run_adb(adb_bin: &str, serial: &str, args: &[&str]) -> Result<String, String> {
    let mut cmd = Command::new(adb_bin);
    if !serial.trim().is_empty() {
        cmd.args(["-s", serial.trim()]);
    }
    cmd.args(args);
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);
    let out = cmd.output().map_err(|e| format!("adb failed: {e}"))?;
    let stdout = String::from_utf8_lossy(&out.stdout).trim().to_string();
    let stderr = String::from_utf8_lossy(&out.stderr).trim().to_string();
    if out.status.success() {
        Ok(stdout)
    } else {
        Err(if !stderr.is_empty() { stderr } else if !stdout.is_empty() { stdout } else { format!("adb exited with {}", out.status) })
    }
}

fn parse_battery(raw: &str) -> String {
    for l in raw.lines() {
        if let Some(v) = l.trim().strip_prefix("level:") {
            if let Ok(pct) = v.trim().parse::<u32>() {
                return format!("{}%", pct.min(100));
            }
        }
    }
    "-".to_string()
}

fn parse_adb_devices(raw: &str) -> Vec<String> {
    raw.lines()
        .filter(|l| !l.trim().is_empty() && !l.starts_with("List of") && !l.starts_with('*'))
        .filter_map(|l| {
            let mut it = l.split_whitespace();
            let ser = it.next()?;
            let st = it.next()?;
            if st == "device" { Some(ser.to_string()) } else { None }
        })
        .collect()
}

fn validate_phone(raw: &str) -> Option<String> {
    let mut out = String::new();
    for (i, c) in raw.trim().chars().enumerate() {
        if c == '+' && i == 0 && out.is_empty() {
            out.push(c);
        } else if c.is_ascii_digit() {
            out.push(c);
        }
    }
    let digits = out.chars().filter(|c| c.is_ascii_digit()).count();
    if (7..=15).contains(&digits) { Some(out) } else { None }
}

struct BulkCallApp {
    adb_bin: String,
    devices: Vec<(String, String)>,
    selected: String,
    phone: String,
    logs: VecDeque<String>,
    status: String,
    calls_placed: usize,
    busy: bool,
    dark: bool,
    tx: Sender<BgMsg>,
    rx: Receiver<BgMsg>,
}

impl BulkCallApp {
    fn new(ctx: &egui::Context) -> Self {
        let (tx, rx) = mpsc::channel();
        let adb_bin = find_adb_bin();
        let mut a = Self {
            adb_bin,
            devices: Vec::new(),
            selected: String::new(),
            phone: String::new(),
            logs: VecDeque::new(),
            status: "Scanning...".to_string(),
            calls_placed: 0,
            busy: false,
            dark: false,
            tx,
            rx,
        };
        a.log("Bulk Call Manager (Native Rust) started");
        a.refresh(ctx);
        a
    }
    fn log(&mut self, msg: impl Into<String>) {
        self.logs.push_back(format!("[{}] {}", Local::now().format("%H:%M:%S"), msg.into()));
        while self.logs.len() > 250 {
            self.logs.pop_front();
        }
    }
    fn refresh(&mut self, ctx: &egui::Context) {
        if self.busy { return; }
        self.busy = true;
        self.status = "Scanning...".to_string();
        let adb = self.adb_bin.clone();
        let tx = self.tx.clone();
        let ctx_c = ctx.clone();
        thread::spawn(move || {
            let res = run_adb(&adb, "", &["devices", "-l"]).map(|out| {
                parse_adb_devices(&out)
                    .into_iter()
                    .map(|ser| {
                        let batt = run_adb(&adb, &ser, &["shell", "dumpsys", "battery"])
                            .map(|b| parse_battery(&b))
                            .unwrap_or_else(|_| "-".to_string());
                        (ser, batt)
                    })
                    .collect()
            });
            let _ = tx.send(BgMsg::Devices(res));
            ctx_c.request_repaint();
        });
    }
    fn poll(&mut self) {
        while let Ok(msg) = self.rx.try_recv() {
            self.busy = false;
            match msg {
                BgMsg::Devices(Ok(devs)) => {
                    if !devs.iter().any(|(s, _)| s == &self.selected) {
                        self.selected = devs.first().map(|(s, _)| s.clone()).unwrap_or_default();
                    }
                    self.status = format!("{} online", devs.len());
                    self.devices = devs;
                }
                BgMsg::Devices(Err(e)) => {
                    self.status = "ADB error".to_string();
                    self.log(e);
                }
                BgMsg::Action { label, result, dialed } => match result {
                    Ok(o) => {
                        if o.contains("Error:") || o.contains("Exception") {
                            self.status = format!("{label} failed");
                            self.log(format!("{label} error: {o}"));
                        } else {
                            if let Some(ph) = dialed {
                                self.calls_placed += 1;
                                self.status = format!("Calling {ph}");
                            } else {
                                self.status = format!("{label} OK");
                            }
                            self.log(format!("{label}: {o}"));
                        }
                    }
                    Err(e) => {
                        self.status = format!("{label} error");
                        self.log(e);
                    }
                },
            }
        }
    }
}

impl eframe::App for BulkCallApp {
    fn update(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        self.poll();
        let p = Palette::new(self.dark);

        egui::TopBottomPanel::top("top").frame(egui::Frame::new().fill(p.bg).inner_margin(Margin::symmetric(14, 10))).show(ctx, |ui| {
            header_bar(ui, &p, "BC", p.emerald, "Bulk Call Manager", "Multi-device ADB dialer & call status dashboard", &self.status, &mut self.dark);
        });

        egui::CentralPanel::default().frame(egui::Frame::new().fill(p.bg).inner_margin(Margin::symmetric(14, 6))).show(ctx, |ui| {
            ui.horizontal(|ui| {
                stat_card(ui, &p, Color32::from_rgb(220, 252, 231), p.emerald, "D", &format!("{}", self.devices.len()), "Online Devices");
                stat_card(ui, &p, Color32::from_rgb(224, 242, 254), p.sky, "C", &format!("{}", self.calls_placed), "Calls Placed");
                stat_card(ui, &p, Color32::from_rgb(224, 231, 255), p.indigo, "L", &format!("{}", self.logs.len()), "Log Entries");
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if ui.add_enabled(!self.busy, egui::Button::new(RichText::new("Refresh Devices").strong().color(Color32::WHITE)).fill(p.sky)).clicked() {
                        self.refresh(ctx);
                    }
                    if accent_btn(ui, "Reset Count", p.amber).clicked() {
                        self.calls_placed = 0;
                        self.status = "Count reset".to_string();
                    }
                });
            });
            ui.add_space(10.0);

            card_frame(&p).show(ui, |ui| {
                ui.label(RichText::new("Dialer Controls").size(15.0).strong().color(p.text));
                ui.add_space(4.0);
                ui.horizontal(|ui| {
                    ui.label(RichText::new("Phone Number:").strong().color(p.muted));
                    ui.add(egui::TextEdit::singleline(&mut self.phone).desired_width(260.0).hint_text("+91 9876543210"));
                    if ui.add_enabled(!self.busy, egui::Button::new(RichText::new("Dial").strong().color(Color32::WHITE)).fill(p.emerald)).clicked() {
                        if self.selected.is_empty() {
                            self.status = "No device".to_string();
                            self.log("Select an online ADB device first.");
                        } else if let Some(ph) = validate_phone(&self.phone) {
                            let ser = self.selected.clone();
                            let adb = self.adb_bin.clone();
                            let tel = format!("tel:{ph}");
                            self.busy = true;
                            self.status = format!("Dialing {ph}...");
                            let tx = self.tx.clone();
                            let ctx_c = ctx.clone();
                            thread::spawn(move || {
                                let res = run_adb(&adb, &ser, &["shell", "am", "start", "-a", "android.intent.action.CALL", "-d", &tel]);
                                let _ = tx.send(BgMsg::Action { label: format!("{ser} dial"), result: res, dialed: Some(ph) });
                                ctx_c.request_repaint();
                            });
                        } else {
                            self.status = "Invalid phone".to_string();
                            self.log("Enter a valid phone number (7-15 digits, optional leading +).");
                        }
                    }
                    if ui.add_enabled(!self.busy, egui::Button::new(RichText::new("Hang Up").strong().color(Color32::WHITE)).fill(p.rose)).clicked() {
                        if self.selected.is_empty() {
                            self.status = "No device".to_string();
                            self.log("Select an online ADB device first.");
                        } else {
                            let ser = self.selected.clone();
                            let adb = self.adb_bin.clone();
                            self.busy = true;
                            self.status = "Ending call...".to_string();
                            let tx = self.tx.clone();
                            let ctx_c = ctx.clone();
                            thread::spawn(move || {
                                let res = run_adb(&adb, &ser, &["shell", "input", "keyevent", "KEYCODE_ENDCALL"]);
                                let _ = tx.send(BgMsg::Action { label: format!("{ser} ENDCALL"), result: res, dialed: None });
                                ctx_c.request_repaint();
                            });
                        }
                    }
                });
            });
            ui.add_space(10.0);

            ui.horizontal_top(|ui| {
                card_frame(&p).show(ui, |ui| {
                    ui.set_width(310.0);
                    ui.set_min_height(330.0);
                    ui.vertical(|ui| {
                        ui.label(RichText::new("Connected Devices").size(14.0).strong().color(p.text));
                        ui.add_space(6.0);
                        if self.devices.is_empty() {
                            ui.label(RichText::new("No online ADB devices connected.\nPlug in an Android phone with USB Debugging enabled.").color(p.muted));
                        } else {
                            let mut picked = None;
                            egui::ScrollArea::vertical().max_height(280.0).show(ui, |ui| {
                                for (s, b) in &self.devices {
                                    let active = self.selected == *s;
                                    let bg = if active { p.indigo } else { p.card_alt };
                                    let fg = if active { Color32::WHITE } else { p.text };
                                    if ui
                                        .add_sized(
                                            [ui.available_width().max(240.0), 36.0],
                                            egui::Button::new(RichText::new(format!("{s}  •  Battery {b}")).strong().color(fg))
                                                .fill(bg)
                                                .stroke(Stroke::new(1.0_f32, if active { p.indigo } else { p.border }))
                                                .corner_radius(egui::CornerRadius::same(10)),
                                        )
                                        .clicked()
                                    {
                                        picked = Some(s.clone());
                                    }
                                }
                            });
                            if let Some(s) = picked { self.selected = s; }
                        }
                    });
                });

                ui.add_space(8.0);
                card_frame(&p).show(ui, |ui| {
                    ui.set_min_height(330.0);
                    ui.vertical(|ui| {
                        ui.horizontal(|ui| {
                            ui.label(RichText::new("Activity Log").size(14.0).strong().color(p.text));
                            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                                if ui.button("Clear").clicked() { self.logs.clear(); }
                                if ui.button("Copy").clicked() {
                                    let joined = self.logs.iter().cloned().collect::<Vec<_>>().join("\n");
                                    match arboard::Clipboard::new().and_then(|mut cb| cb.set_text(joined)) {
                                        Ok(()) => self.status = "Logs copied".to_string(),
                                        Err(e) => self.status = format!("Copy failed: {e}"),
                                    }
                                }
                            });
                        });
                        egui::ScrollArea::vertical().stick_to_bottom(true).max_height(280.0).show(ui, |ui| {
                            for l in &self.logs { ui.monospace(l); }
                        });
                    });
                });
            });
        });
    }
}

fn main() -> eframe::Result<()> {
    let opts = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default().with_inner_size([1120.0, 720.0]),
        ..Default::default()
    };
    eframe::run_native(
        "Bulk Call Manager",
        opts,
        Box::new(|cc| {
            apply_theme(&cc.egui_ctx, false);
            Ok(Box::new(BulkCallApp::new(&cc.egui_ctx)))
        }),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn test_battery_and_devices() {
        assert_eq!(parse_battery("  status: 2\n  level: 84\n"), "84%");
        assert_eq!(parse_battery("  level: foo\n"), "-");
        assert_eq!(parse_adb_devices("List of devices attached\nSER1\tdevice\nSER2\tunauthorized\n"), vec!["SER1"]);
        assert_eq!(validate_phone("+91 98765-43210").as_deref(), Some("+919876543210"));
        assert!(validate_phone("12").is_none());
    }
}
