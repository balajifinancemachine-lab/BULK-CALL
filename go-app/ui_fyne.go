package main

import (
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"

	"fyne.io/fyne/v2"
	"fyne.io/fyne/v2/app"
	"fyne.io/fyne/v2/container"
	"fyne.io/fyne/v2/theme"
	"fyne.io/fyne/v2/widget"
)

func runAppFyneGUI(apiURL string) {
	a := app.NewWithID("com.jmd." + strings.ToLower(strings.ReplaceAll(appTitle, " ", "")))
	isDark := true
	a.Settings().SetTheme(theme.DarkTheme())

	w := a.NewWindow(appTitle + " — Native Go (Fyne)")
	w.Resize(fyne.NewSize(1080, 700))

	statusLbl := widget.NewLabel("Ready | " + apiURL)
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
		container.NewHBox(statusLbl, themeBtn),
	)

	fileView := widget.NewMultiLineEntry()
	fileView.Disable()
	refreshFiles := func() {
		ents, err := os.ReadDir(appDir)
		if err != nil {
			fileView.SetText("Error: " + err.Error())
			return
		}
		var sb strings.Builder
		sb.WriteString("Directory: " + appDir + "\n\n")
		for _, e := range ents {
			kind := "FILE"
			if e.IsDir() {
				kind = "DIR "
			}
			info, _ := e.Info()
			var sz int64
			if info != nil {
				sz = info.Size()
			}
			sb.WriteString(fmt.Sprintf("[%s]  %-36s  %10d bytes\n", kind, e.Name(), sz))
		}
		fileView.SetText(sb.String())
	}
	refreshFiles()

	openFolderBtn := widget.NewButton("Open Folder", func() {
		cmd := exec.Command("explorer.exe", appDir)
		cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: 0x08000000}
		_ = cmd.Start()
	})
	extractBtn := widget.NewButton("Extract Source", func() {
		dest := filepath.Join(appDir, "extracted_source")
		if err := extractSource(dest); err != nil {
			statusLbl.SetText("Extract error: " + err.Error())
		} else {
			statusLbl.SetText("Extracted to " + dest)
			refreshFiles()
		}
	})
	extractBtn.Importance = widget.HighImportance

	toolbar := container.NewHBox(
		widget.NewButton("Refresh Files", refreshFiles),
		openFolderBtn,
		extractBtn,
	)

	w.SetContent(container.NewBorder(
		container.NewVBox(header, widget.NewSeparator(), toolbar),
		nil, nil, nil,
		fileView,
	))
	w.ShowAndRun()
}