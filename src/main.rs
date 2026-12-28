#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use chrono::Local;
use eframe::egui;
use std::os::windows::process::CommandExt;
use std::process::Command;

const CREATE_NO_WINDOW: u32 = 0x0800_0000;

fn run_adb(serial: &str, args: &[&str]) -> Result<String, String> {
    let mut cmd = Command::new("adb");
    if !serial.trim().is_empty() {
        cmd.args(["-s", serial.trim()]);
    }
    cmd.args(args).creation_flags(CREATE_NO_WINDOW);
    let out = cmd.output().map_err(|e| format!("adb failed: {e}"))?;
    if out.status.success() {
        Ok(String::from_utf8_lossy(&out.stdout).trim().to_string())
    } else {
        Err(String::from_utf8_lossy(&out.stderr).trim().to_string())
    }
}

fn parse_battery(raw: &str) -> String {
    for l in raw.lines() {
        let t = l.trim();
        if let Some(v) = t.strip_prefix("level:") {
            return format!("{}%", v.trim());
        }
    }
    "-".to_string()
}

struct BulkCallApp {
    devices: Vec<(String, String)>,
    selected: String,
    phone: String,
    logs: Vec<String>,
    status: String,
}

impl BulkCallApp {
    fn new() -> Self {
        let mut a = Self {
            devices: Vec::new(),
            selected: String::new(),
            phone: String::new(),
            logs: Vec::new(),
            status: "Ready".to_string(),
        };
        a.log("Bulk Call Manager (Native Rust) started");
        a.refresh();
        a
    }
    fn log(&mut self, msg: impl Into<String>) {
        self.logs.push(format!("[{}] {}", Local::now().format("%H:%M:%S"), msg.into()));
    }
    fn refresh(&mut self) {
        match run_adb("", &["devices", "-l"]) {
            Ok(out) => {
                let mut devs = Vec::new();
                for l in out.lines().filter(|l| !l.trim().is_empty() && !l.starts_with("List of") && !l.starts_with('*')) {
                    if let Some(ser) = l.split_whitespace().next() {
                        let batt = run_adb(ser, &["shell", "dumpsys", "battery"])
                            .map(|b| parse_battery(&b))
                            .unwrap_or_else(|_| "-".to_string());
                        devs.push((ser.to_string(), batt));
                    }
                }
                if self.selected.is_empty() {
                    if let Some((s, _)) = devs.first() {
                        self.selected = s.clone();
                    }
                }
                self.status = format!("{} device(s)", devs.len());
                self.devices = devs;
            }
            Err(e) => self.log(e),
        }
    }
}

impl eframe::App for BulkCallApp {
    fn update(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        egui::TopBottomPanel::top("top").show(ctx, |ui| {
            ui.horizontal(|ui| {
                ui.heading("Bulk Call Manager");
                ui.separator();
                if ui.button("Refresh Devices").clicked() {
                    self.refresh();
                }
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    ui.label(egui::RichText::new(&self.status).strong().color(egui::Color32::from_rgb(16, 198, 138)));
                });
            });
        });

        egui::CentralPanel::default().show(ctx, |ui| {
            ui.strong("Connected Devices");
            for (s, b) in self.devices.clone() {
                ui.horizontal(|ui| {
                    ui.selectable_value(&mut self.selected, s.clone(), &s);
                    ui.label(format!("Battery: {b}"));
                });
            }
            ui.separator();
            ui.horizontal(|ui| {
                ui.label("Phone:");
                ui.text_edit_singleline(&mut self.phone);
                if ui.button("Dial").clicked() {
                    let p: String = self.phone.chars().filter(|c| c.is_ascii_digit() || *c == '+').collect();
                    let ser = self.selected.clone();
                    let tel = format!("tel:{p}");
                    match run_adb(&ser, &["shell", "am", "start", "-a", "android.intent.action.CALL", "-d", &tel]) {
                        Ok(o) => self.log(format!("{ser}: dial {p} -> {o}")),
                        Err(e) => self.log(e),
                    }
                }
                if ui.button("Hang Up").clicked() {
                    let ser = self.selected.clone();
                    let _ = run_adb(&ser, &["shell", "input", "keyevent", "KEYCODE_ENDCALL"]);
                    self.log(format!("{ser}: ENDCALL"));
                }
            });
            ui.separator();
            ui.strong("Logs");
            egui::ScrollArea::vertical().show(ui, |ui| {
                for l in &self.logs {
                    ui.monospace(l);
                }
            });
        });
    }
}

fn main() -> eframe::Result<()> {
    let opts = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default().with_inner_size([1060.0, 680.0]),
        ..Default::default()
    };
    eframe::run_native(
        "Bulk Call Manager (Rust)",
        opts,
        Box::new(|cc| {
            cc.egui_ctx.set_visuals(egui::Visuals::dark());
            Ok(Box::new(BulkCallApp::new()))
        }),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn test_battery_parse() {
        assert_eq!(parse_battery("  status: 2\n  level: 84\n"), "84%");
    }
}
