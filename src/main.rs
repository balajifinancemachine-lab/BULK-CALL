#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod theme;

use chrono::Local;
use eframe::egui::{self, Color32, Margin, RichText, Stroke};
use std::collections::VecDeque;
#[cfg(windows)]
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Receiver, Sender};
use std::sync::Arc;
use std::thread;
use theme::{accent_btn, apply_theme, card_frame, header_bar, stat_card, Palette};

struct BusyGuard(Arc<AtomicBool>);
impl Drop for BusyGuard {
    fn drop(&mut self) {
        self.0.store(false, Ordering::SeqCst);
    }
}

#[derive(Default, serde::Deserialize)]
struct BulkCallConfig {
    #[serde(default)]
    theme: String,
    #[serde(default)]
    last_device: String,
}

fn load_bulk_config(root: &std::path::Path) -> BulkCallConfig {
    std::fs::read_to_string(root.join("config.json"))
        .ok()
        .and_then(|s| serde_json::from_str::<BulkCallConfig>(&s).ok())
        .unwrap_or_default()
}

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
        return bundled.to_string_lossy().into_owned();
    }
    which::which("adb")
        .map(|p| p.to_string_lossy().into_owned())
        .unwrap_or_else(|_| "adb".to_string())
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
    root: PathBuf,
    adb_bin: String,
    devices: Vec<(String, String)>,
    selected: String,
    phone: String,
    saved_numbers: Vec<String>,
    logs: VecDeque<String>,
    status: String,
    calls_placed: usize,
    busy: Arc<AtomicBool>,
    dark: bool,
    tx: Sender<BgMsg>,
    rx: Receiver<BgMsg>,
}

impl BulkCallApp {
    fn new(ctx: &egui::Context) -> Self {
        let root = app_dir();
        let cfg = load_bulk_config(&root);
        let dark = cfg.theme.eq_ignore_ascii_case("dark");
        apply_theme(ctx, dark);
        let (tx, rx) = mpsc::channel();
        let adb_bin = find_adb_bin();
        let mut a = Self {
            root,
            adb_bin,
            devices: Vec::new(),
            selected: cfg.last_device,
            phone: String::new(),
            saved_numbers: Vec::new(),
            logs: VecDeque::new(),
            status: "Scanning...".to_string(),
            calls_placed: 0,
            busy: Arc::new(AtomicBool::new(false)),
            dark,
            tx,
            rx,
        };
        a.log("Bulk Call Manager (Native Rust) started");
        a.refresh(ctx);
        a
    }
    fn load_list_file(&mut self) {
        if let Some(path) = rfd::FileDialog::new()
            .set_directory(&self.root)
            .add_filter("Number Lists", &["csv", "txt"])
            .pick_file()
        {
            let mut found = Vec::new();
            let is_csv = path
                .extension()
                .and_then(|s| s.to_str())
                .is_some_and(|e| e.eq_ignore_ascii_case("csv"));
            let res = if is_csv {
                csv::ReaderBuilder::new()
                    .has_headers(false)
                    .from_path(&path)
                    .map(|mut rdr| {
                        for rec in rdr.records().flatten() {
                            for field in rec.iter() {
                                if let Some(ph) = validate_phone(field) {
                                    found.push(ph);
                                    break;
                                }
                            }
                        }
                    })
                    .map_err(|e| e.to_string())
            } else {
                std::fs::read_to_string(&path)
                    .map(|txt| {
                        for line in txt.lines() {
                            if let Some(ph) = validate_phone(line) {
                                found.push(ph);
                            }
                        }
                    })
                    .map_err(|e| e.to_string())
            };
            match res {
                Ok(()) => {
                    if self.phone.is_empty() {
                        if let Some(first) = found.first() {
                            self.phone = first.clone();
                        }
                    }
                    self.status = format!("Loaded {} numbers", found.len());
                    self.log(format!("Loaded {} valid number(s) from {}", found.len(), path.display()));
                    self.saved_numbers = found;
                }
                Err(e) => {
                    self.status = "List load error".to_string();
                    self.log(format!("Failed loading {}: {e}", path.display()));
                }
            }
        }
    }
    fn export_list_csv(&mut self) {
        if self.saved_numbers.is_empty() {
            self.status = "No list loaded".to_string();
            return;
        }
        if let Some(out) = rfd::FileDialog::new()
            .set_directory(&self.root)
            .set_file_name("numbers_export.csv")
            .add_filter("CSV", &["csv"])
            .save_file()
        {
            match csv::Writer::from_path(&out).and_then(|mut wtr| {
                wtr.write_record(["phone"])?;
                for p in &self.saved_numbers {
                    wtr.write_record([p.as_str()])?;
                }
                wtr.flush().map_err(Into::into)
            }) {
                Ok(()) => {
                    self.status = "Exported CSV".to_string();
                    self.log(format!("Exported {} number(s) to {}", self.saved_numbers.len(), out.display()));
                }
                Err(e) => {
                    self.status = "Export error".to_string();
                    self.log(format!("CSV export failed: {e}"));
                }
            }
        }
    }
    fn log(&mut self, msg: impl Into<String>) {
        self.logs.push_back(format!("[{}] {}", Local::now().format("%H:%M:%S"), msg.into()));
        while self.logs.len() > 250 {
            self.logs.pop_front();
        }
    }
    fn refresh(&mut self, ctx: &egui::Context) {
        if self.busy.swap(true, Ordering::SeqCst) { return; }
        self.status = "Scanning...".to_string();
        let adb = self.adb_bin.clone();
        let tx = self.tx.clone();
        let ctx_c = ctx.clone();
        let busy_flag = Arc::clone(&self.busy);
        thread::spawn(move || {
            let _guard = BusyGuard(busy_flag);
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
            self.busy.store(false, Ordering::SeqCst);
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

        let is_busy = self.busy.load(Ordering::SeqCst);
        egui::CentralPanel::default().frame(egui::Frame::new().fill(p.bg).inner_margin(Margin::symmetric(14, 6))).show(ctx, |ui| {
            ui.horizontal(|ui| {
                stat_card(ui, &p, Color32::from_rgb(220, 252, 231), p.emerald, "D", &format!("{}", self.devices.len()), "Online Devices");
                stat_card(ui, &p, Color32::from_rgb(224, 242, 254), p.sky, "C", &format!("{}", self.calls_placed), "Calls Placed");
                stat_card(ui, &p, Color32::from_rgb(224, 231, 255), p.indigo, "N", &format!("{}", self.saved_numbers.len()), "Loaded Numbers");
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if ui.add_enabled(!is_busy, egui::Button::new(RichText::new("Refresh Devices").strong().color(Color32::WHITE)).fill(p.sky)).clicked() {
                        self.refresh(ctx);
                    }
                    if accent_btn(ui, "Reset Count", p.amber).clicked() {
                        self.calls_placed = 0;
                        self.status = "Count reset".to_string();
                    }
                    if accent_btn(ui, "Export CSV", p.violet).clicked() {
                        self.export_list_csv();
                    }
                    if accent_btn(ui, "Load List", p.indigo).clicked() {
                        self.load_list_file();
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
                    if ui.add_enabled(!is_busy, egui::Button::new(RichText::new("Dial").strong().color(Color32::WHITE)).fill(p.emerald)).clicked() {
                        if self.selected.is_empty() {
                            self.status = "No device".to_string();
                            self.log("Select an online ADB device first.");
                        } else if let Some(ph) = validate_phone(&self.phone) {
                            if !self.busy.swap(true, Ordering::SeqCst) {
                                let ser = self.selected.clone();
                                let adb = self.adb_bin.clone();
                                let tel = format!("tel:{ph}");
                                self.status = format!("Dialing {ph}...");
                                let tx = self.tx.clone();
                                let ctx_c = ctx.clone();
                                let busy_flag = Arc::clone(&self.busy);
                                thread::spawn(move || {
                                    let _guard = BusyGuard(busy_flag);
                                    let res = run_adb(&adb, &ser, &["shell", "am", "start", "-a", "android.intent.action.CALL", "-d", &tel]);
                                    let _ = tx.send(BgMsg::Action { label: format!("{ser} dial"), result: res, dialed: Some(ph) });
                                    ctx_c.request_repaint();
                                });
                            }
                        } else {
                            self.status = "Invalid phone".to_string();
                            self.log("Enter a valid phone number (7-15 digits, optional leading +).");
                        }
                    }
                    if ui.add_enabled(!is_busy, egui::Button::new(RichText::new("Hang Up").strong().color(Color32::WHITE)).fill(p.rose)).clicked() {
                        if self.selected.is_empty() {
                            self.status = "No device".to_string();
                            self.log("Select an online ADB device first.");
                        } else if !self.busy.swap(true, Ordering::SeqCst) {
                            let ser = self.selected.clone();
                            let adb = self.adb_bin.clone();
                            self.status = "Ending call...".to_string();
                            let tx = self.tx.clone();
                            let ctx_c = ctx.clone();
                            let busy_flag = Arc::clone(&self.busy);
                            thread::spawn(move || {
                                let _guard = BusyGuard(busy_flag);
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
