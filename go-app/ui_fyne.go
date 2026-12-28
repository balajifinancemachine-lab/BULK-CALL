package main

import (
	"bytes"
	"encoding/json"
	"io"
	"net/http"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"time"

	"fyne.io/fyne/v2"
	"fyne.io/fyne/v2/app"
	"fyne.io/fyne/v2/container"
	"fyne.io/fyne/v2/theme"
	"fyne.io/fyne/v2/widget"
)

func bcGet(u string) string {
	c := http.Client{Timeout: 8 * time.Second}
	r, err := c.Get(u)
	if err != nil {
		return "Error: " + err.Error()
	}
	defer r.Body.Close()
	b, _ := io.ReadAll(r.Body)
	var buf bytes.Buffer
	if json.Indent(&buf, b, "", "  ") == nil {
		return buf.String()
	}
	return string(b)
}

func runAppFyneGUI(apiURL string) {
	a := app.NewWithID("com.jmd.bulkcall")
	isDark := true
	a.Settings().SetTheme(theme.DarkTheme())
	w := a.NewWindow(appTitle + " — Native Go (Fyne)")
	w.Resize(fyne.NewSize(1100, 720))

	status := widget.NewLabel("Ready")
	themeBtn := widget.NewButton("Light Theme", nil)
	themeBtn.OnTapped = func() {
		isDark = !isDark
		if isDark {
			a.Settings().SetTheme(theme.DarkTheme())
			themeBtn.SetText("Light Theme")
		} else {
			a.Settings().SetTheme(theme.LightTheme())
			themeBtn.SetText("Dark Theme")
		}
	}
	header := container.NewBorder(nil, nil,
		widget.NewLabelWithStyle(appTitle, fyne.TextAlignLeading, fyne.TextStyle{Bold: true}),
		container.NewHBox(status, themeBtn),
	)

	devOut := widget.NewMultiLineEntry()
	devOut.Disable()
	loadDevs := func() { devOut.SetText(bcGet(apiURL + "/api/devices")); status.SetText("Devices refreshed") }
	loadDevs()
	devTab := container.NewBorder(
		container.NewHBox(
			widget.NewButton("Refresh Devices", loadDevs),
			widget.NewButton("Check Battery", func() { devOut.SetText(bcGet(apiURL + "/api/battery")); status.SetText("Battery checked") }),
		),
		nil, nil, nil, devOut,
	)

	serial := widget.NewEntry()
	serial.SetPlaceHolder("Optional device serial")
	phone := widget.NewEntry()
	phone.SetPlaceHolder("Phone number to dial")
	dialOut := widget.NewMultiLineEntry()
	dialOut.Disable()
	dialBtn := widget.NewButton("Dial Number", func() {
		body, _ := json.Marshal(map[string]string{"serial": strings.TrimSpace(serial.Text), "phone": strings.TrimSpace(phone.Text)})
		resp, err := http.Post(apiURL+"/api/dial", "application/json", bytes.NewReader(body))
		if err != nil {
			dialOut.SetText("Error: " + err.Error())
			return
		}
		defer resp.Body.Close()
		b, _ := io.ReadAll(resp.Body)
		dialOut.SetText(string(b))
		status.SetText("Dial sent")
	})
	dialBtn.Importance = widget.HighImportance
	hangBtn := widget.NewButton("Hang Up", func() {
		body, _ := json.Marshal(map[string]string{"serial": strings.TrimSpace(serial.Text)})
		resp, err := http.Post(apiURL+"/api/hangup", "application/json", bytes.NewReader(body))
		if err != nil {
			dialOut.SetText("Error: " + err.Error())
			return
		}
		defer resp.Body.Close()
		b, _ := io.ReadAll(resp.Body)
		dialOut.SetText(string(b))
		status.SetText("Hangup sent")
	})
	hangBtn.Importance = widget.DangerImportance
	dialTab := container.NewBorder(
		container.NewVBox(widget.NewForm(widget.NewFormItem("Serial", serial), widget.NewFormItem("Phone", phone)), container.NewHBox(dialBtn, hangBtn)),
		nil, nil, nil, dialOut,
	)

	infoView := widget.NewMultiLineEntry()
	infoView.Disable()
	infoView.SetText(bcGet(apiURL + "/api/info"))
	srcTab := container.NewBorder(
		container.NewHBox(
			widget.NewButton("Open Folder", func() { cmd := exec.Command("explorer.exe", appDir); cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: 0x08000000}; _ = cmd.Start() }),
			widget.NewButton("Extract Source", func() {
				if err := extractSource(filepath.Join(appDir, "extracted_source")); err != nil {
					status.SetText("Error: " + err.Error())
				} else {
					status.SetText("Source extracted")
				}
			}),
		),
		nil, nil, nil, infoView,
	)

	tabs := container.NewAppTabs(
		container.NewTabItem("Devices", devTab),
		container.NewTabItem("Dialer", dialTab),
		container.NewTabItem("Info & Source", srcTab),
	)
	tabs.SetTabLocation(container.TabLocationLeading)
	w.SetContent(container.NewBorder(header, nil, nil, nil, tabs))
	w.ShowAndRun()
}
