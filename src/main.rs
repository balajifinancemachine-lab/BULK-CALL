#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod theme;

use chrono::Local;
use eframe::egui::{self, Color32, Margin, RichText, Stroke};
use std::os::windows::process::CommandExt;
use std::process::Command;
use theme::{accent_btn, apply_theme, card_frame, header_bar, stat_card, Palette};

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
    calls_placed: usize,
    dark: bool,
}

impl BulkCallApp {
    fn new() -> Self {
        let mut a = Self {
            devices: Vec::new(),
            selected: String::new(),
            phone: String::new(),
            logs: Vec::new(),
            status: "Ready".to_string(),
            calls_placed: 0,
            dark: false,
        };
        a.log("Bulk Call Manager (Native Rust) started");
        a.refresh();
        a
    }
    fn log(&mut self, msg: impl Into<String>) {
        self.logs.push(format!("[{}] {}", Local::now().format("%H:%M:%S"), msg.into()));
        if self.logs.len() > 250 {
            self.logs.remove(0);
        }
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
        let p = Palette::new(self.dark);

        egui::TopBottomPanel::top("top").frame(egui::Frame::new().fill(p.bg).inner_margin(Margin::symmetric(14, 10))).show(ctx, |ui| {
            header_bar(
                ui,
                &p,
                "BC",
                p.emerald,
                "Bulk Call Manager",
                "Multi-device ADB dialer & call status dashboard",
                &self.status,
                &mut self.dark,
            );
        });

        let p = Palette::new(self.dark);
        egui::CentralPanel::default().frame(egui::Frame::new().fill(p.bg).inner_margin(Margin::symmetric(14, 6))).show(ctx, |ui| {
            ui.horizontal(|ui| {
                stat_card(ui, &p, Color32::from_rgb(220, 252, 231), p.emerald, "D", &format!("{}", self.devices.len()), "Connected Devices");
                stat_card(ui, &p, Color32::from_rgb(224, 242, 254), p.sky, "C", &format!("{}", self.calls_placed), "Calls Placed");
                stat_card(ui, &p, Color32::from_rgb(224, 231, 255), p.indigo, "L", &format!("{}", self.logs.len()), "Log Entries");
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if accent_btn(ui, "Refresh Devices", p.sky).clicked() {
                        self.refresh();
                    }
                });
            });
            ui.add_space(10.0);

            card_frame(&p).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.label(RichText::new("Dialer Controls").size(15.0).strong().color(p.text));
                ui.add_space(4.0);
                ui.horizontal(|ui| {
                    ui.label(RichText::new("Phone Number:").strong().color(p.muted));
                    ui.add(egui::TextEdit::singleline(&mut self.phone).desired_width(260.0).hint_text("+91 9876543210"));
                    if accent_btn(ui, "Dial", p.emerald).clicked() {
                        let ph: String = self.phone.chars().filter(|c| c.is_ascii_digit() || *c == '+').collect();
                        let ser = self.selected.clone();
                        let tel = format!("tel:{ph}");
                        match run_adb(&ser, &["shell", "am", "start", "-a", "android.intent.action.CALL", "-d", &tel]) {
                            Ok(o) => {
                                self.calls_placed += 1;
                                self.status = format!("Calling {ph}");
                                self.log(format!("{ser}: dial {ph} -> {o}"));
                            }
                            Err(e) => self.log(e),
                        }
                    }
                    if accent_btn(ui, "Hang Up", p.rose).clicked() {
                        let ser = self.selected.clone();
                        let _ = run_adb(&ser, &["shell", "input", "keyevent", "KEYCODE_ENDCALL"]);
                        self.status = "Ended call".to_string();
                        self.log(format!("{ser}: ENDCALL"));
                    }
                });
            });
            ui.add_space(10.0);

            ui.horizontal_top(|ui| {
                card_frame(&p).show(ui, |ui| {
                    ui.set_width(300.0);
                    ui.set_min_height(330.0);
                    ui.vertical(|ui| {
                        ui.label(RichText::new("Connected Devices").size(14.0).strong().color(p.text));
                        ui.add_space(6.0);
                        if self.devices.is_empty() {
                            ui.label(RichText::new("No ADB devices connected.\nPlug in an Android phone with USB Debugging enabled.").color(p.muted));
                        } else {
                            for (s, b) in self.devices.clone() {
                                let active = self.selected == s;
                                let bg = if active { p.indigo } else { p.card_alt };
                                let fg = if active { Color32::WHITE } else { p.text };
                                if ui
                                    .add_sized(
                                        [285.0, 36.0],
                                        egui::Button::new(RichText::new(format!("{s}  •  Battery {b}")).strong().color(fg))
                                            .fill(bg)
                                            .stroke(Stroke::new(1.0, if active { p.indigo } else { p.border }))
                                            .corner_radius(egui::CornerRadius::same(10)),
                                    )
                                    .clicked()
                                {
                                    self.selected = s;
                                }
                            }
                        }
                    });
                });

                ui.add_space(8.0);
                card_frame(&p).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.set_min_height(330.0);
                    ui.vertical(|ui| {
                        ui.horizontal(|ui| {
                            ui.label(RichText::new("Activity Log").size(14.0).strong().color(p.text));
                            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                                if ui.button("Clear").clicked() {
                                    self.logs.clear();
                                }
                                if ui.button("Copy").clicked() {
                                    if let Ok(mut cb) = arboard::Clipboard::new() {
                                        let _ = cb.set_text(self.logs.join("\n"));
                                    }
                                }
                            });
                        });
                        egui::ScrollArea::vertical().max_height(280.0).show(ui, |ui| {
                            for l in &self.logs {
                                ui.monospace(l);
                            }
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
