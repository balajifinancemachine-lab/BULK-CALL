package main

import (
	"archive/zip"
	"bytes"
	"embed"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"io/fs"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"time"
)

//go:embed web/*
var webFS embed.FS

//go:embed source.zip
var sourceZipBytes []byte

const (
	appTitle    = "ADB Bulk Call Console"
	defaultPort = 18104
)

var appDir string

func detectAppDir() string {
	if exe, err := os.Executable(); err == nil {
		return filepath.Dir(exe)
	}
	wd, _ := os.Getwd()
	return wd
}

func extractSource(dest string) error {
	if dest == "" {
		dest = filepath.Join(appDir, "extracted_source")
	}
	if err := os.MkdirAll(dest, 0o755); err != nil {
		return err
	}
	r, err := zip.NewReader(bytes.NewReader(sourceZipBytes), int64(len(sourceZipBytes)))
	if err != nil {
		return err
	}
	for _, f := range r.File {
		target := filepath.Join(dest, filepath.FromSlash(f.Name))
		if !strings.HasPrefix(filepath.Clean(target), filepath.Clean(dest)+string(os.PathSeparator)) && filepath.Clean(target) != filepath.Clean(dest) {
			continue
		}
		if f.FileInfo().IsDir() {
			_ = os.MkdirAll(target, 0o755)
			continue
		}
		_ = os.MkdirAll(filepath.Dir(target), 0o755)
		rc, err := f.Open()
		if err != nil {
			return err
		}
		out, err := os.Create(target)
		if err != nil {
			_ = rc.Close()
			return err
		}
		_, err = io.Copy(out, rc)
		_ = rc.Close()
		_ = out.Close()
		if err != nil {
			return err
		}
	}
	return nil
}

func findAppBrowser() string {
	for _, c := range []string{
		`C:\Program Files\Google\Chrome\Application\chrome.exe`,
		`C:\Program Files (x86)\Google\Chrome\Application\chrome.exe`,
		`C:\Program Files\Chromium\Application\chrome.exe`,
		`C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe`,
		`C:\Program Files\Microsoft\Edge\Application\msedge.exe`,
	} {
		if _, err := os.Stat(c); err == nil {
			return c
		}
	}
	return ""
}

func openAppContainer(url string) {
	if b := findAppBrowser(); b != "" {
		cmd := exec.Command(b, "--app="+url, "--window-size=1280,820")
		cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: 0x08000000}
		_ = cmd.Start()
		return
	}
	cmd := exec.Command("rundll32", "url.dll,FileProtocolHandler", url)
	cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: 0x08000000}
	_ = cmd.Start()
}

func pickPort(preferred int) (net.Listener, int, error) {
	if ln, err := net.Listen("tcp", fmt.Sprintf("127.0.0.1:%d", preferred)); err == nil {
		return ln, preferred, nil
	}
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		return nil, 0, err
	}
	return ln, ln.Addr().(*net.TCPAddr).Port, nil
}

func writeJSON(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(v)
}

func runADB(args ...string) (string, error) {
	cmd := exec.Command("adb", args...)
	cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: 0x08000000}
	out, err := cmd.CombinedOutput()
	return string(out), err
}

func listDevices() []map[string]string {
	out, _ := runADB("devices", "-l")
	var list []map[string]string
	for _, line := range strings.Split(out, "\n") {
		line = strings.TrimSpace(line)
		if line == "" || strings.HasPrefix(line, "List of") || strings.HasPrefix(line, "*") {
			continue
		}
		f := strings.Fields(line)
		if len(f) >= 2 {
			list = append(list, map[string]string{"serial": f[0], "state": f[1], "info": strings.Join(f[2:], " ")})
		}
	}
	return list
}

func main() {
	appDir = detectAppDir()
	extractFlag := flag.String("extract-source", "", "Extract embedded source codebase and exit")
	extractDefault := flag.Bool("extract", false, "Extract embedded source codebase to ./extracted_source and exit")
	portFlag := flag.Int("port", defaultPort, "Localhost HTTP port")
	noBrowser := flag.Bool("no-browser", false, "Start server without opening container window")
	flag.Parse()

	if *extractDefault || *extractFlag != "" {
		if err := extractSource(*extractFlag); err != nil {
			os.Exit(1)
		}
		os.Exit(0)
	}

	ln, port, err := pickPort(*portFlag)
	if err != nil {
		os.Exit(1)
	}
	url := fmt.Sprintf("http://127.0.0.1:%d", port)

	mux := http.NewServeMux()
	sub, _ := fs.Sub(webFS, "web")
	mux.Handle("/", http.FileServer(http.FS(sub)))

	mux.HandleFunc("/api/info", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, 200, map[string]any{"app": appTitle, "source_size_kb": len(sourceZipBytes) / 1024})
	})
	mux.HandleFunc("/api/devices", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, 200, map[string]any{"devices": listDevices()})
	})
	mux.HandleFunc("/api/dial", func(w http.ResponseWriter, r *http.Request) {
		var body struct {
			Serial string `json:"serial"`
			Number string `json:"number"`
		}
		_ = json.NewDecoder(io.LimitReader(r.Body, 4096)).Decode(&body)
		if body.Number == "" {
			writeJSON(w, 400, map[string]any{"ok": false, "error": "number required"})
			return
		}
		num := strings.ReplaceAll(strings.TrimSpace(body.Number), "#", "%23")
		args := []string{}
		if body.Serial != "" {
			args = append(args, "-s", body.Serial)
		}
		args = append(args, "shell", "am", "start", "-a", "android.intent.action.CALL", "-d", "tel:"+num)
		out, err := runADB(args...)
		writeJSON(w, 200, map[string]any{"ok": err == nil, "output": out})
	})
	mux.HandleFunc("/api/hangup", func(w http.ResponseWriter, r *http.Request) {
		serial := r.URL.Query().Get("serial")
		args := []string{}
		if serial != "" {
			args = append(args, "-s", serial)
		}
		args = append(args, "shell", "input", "keyevent", "KEYCODE_ENDCALL")
		out, err := runADB(args...)
		writeJSON(w, 200, map[string]any{"ok": err == nil, "output": out})
	})
	mux.HandleFunc("/api/battery", func(w http.ResponseWriter, r *http.Request) {
		serial := r.URL.Query().Get("serial")
		args := []string{}
		if serial != "" {
			args = append(args, "-s", serial)
		}
		args = append(args, "shell", "dumpsys", "battery")
		out, _ := runADB(args...)
		writeJSON(w, 200, map[string]any{"output": out})
	})
	mux.HandleFunc("/api/source.zip", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/zip")
		w.Header().Set("Content-Disposition", `attachment; filename="BulkCallManager_source.zip"`)
		_, _ = w.Write(sourceZipBytes)
	})
	mux.HandleFunc("/api/extract-source", func(w http.ResponseWriter, r *http.Request) {
		dest := filepath.Join(appDir, "extracted_source")
		if err := extractSource(dest); err != nil {
			writeJSON(w, 500, map[string]any{"ok": false, "error": err.Error()})
			return
		}
		writeJSON(w, 200, map[string]any{"ok": true, "path": dest})
	})
	mux.HandleFunc("/api/shutdown", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, 200, map[string]any{"ok": true})
		go func() { time.Sleep(150 * time.Millisecond); os.Exit(0) }()
	})

	if !*noBrowser {
		go func() { time.Sleep(250 * time.Millisecond); openAppContainer(url) }()
	}
	_ = http.Serve(ln, mux)
}
