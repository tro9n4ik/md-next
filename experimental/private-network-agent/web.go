package main

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"crypto/tls"
	"crypto/x509"
	_ "embed"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"time"
)

//go:embed web.html
var webHTML string

type Bundle struct {
	Format       int   `json:"format"`
	Config       Local `json:"config"`
	Certificates struct {
		CA          string `json:"ca_pem"`
		Certificate string `json:"certificate_pem"`
		PrivateKey  string `json:"private_key_pem"`
	} `json:"certificates"`
}
type AgentStatus struct {
	State          string     `json:"state"`
	Message        string     `json:"message"`
	Server         string     `json:"server"`
	AgentID        string     `json:"agent_id"`
	Expires        string     `json:"expires"`
	Resources      int        `json:"resources"`
	Version        string     `json:"version"`
	CSRF           string     `json:"csrf,omitempty"`
	Targets        []Target   `json:"targets"`
	Pending        []Resource `json:"pending"`
	Renewal        string     `json:"renewal"`
	RenewalChecked string     `json:"renewal_checked"`
}
type Manager struct {
	op              sync.Mutex
	mu              sync.RWMutex
	ctx             context.Context
	directory, frpc string
	cancel          context.CancelFunc
	done            chan struct{}
	generation      int
	status          AgentStatus
	active          *Local
	renewWake       chan struct{}
	legacy          string
}

func randomID() string {
	b := make([]byte, 24)
	if _, err := rand.Read(b); err != nil {
		panic(err)
	}
	return hex.EncodeToString(b)
}
func writeAtomic(path string, data []byte) error {
	f, err := os.CreateTemp(filepath.Dir(path), ".next-")
	if err != nil {
		return err
	}
	name := f.Name()
	defer os.Remove(name)
	if err = f.Chmod(0600); err == nil {
		_, err = f.Write(data)
	}
	if err == nil {
		err = f.Sync()
	}
	closeErr := f.Close()
	if err == nil {
		err = closeErr
	}
	if err != nil {
		return err
	}
	if err = os.Rename(name, path); err != nil {
		return err
	}
	return syncDirectory(filepath.Dir(path))
}

func syncDirectory(path string) error {
	if runtime.GOOS == "windows" {
		return nil
	}
	f, err := os.Open(path)
	if err != nil {
		return err
	}
	defer f.Close()
	return f.Sync()
}

func (m *Manager) close() { m.op.Lock(); defer m.op.Unlock(); m.stop() }
func (m *Manager) stop() {
	if m.cancel != nil {
		m.cancel()
		<-m.done
		m.cancel = nil
	}
}
func (m *Manager) start(c Local) {
	m.mu.Lock()
	m.generation++
	m.active = &c
	gen := m.generation
	m.status = AgentStatus{State: "connecting", Message: "Подключение…", Server: c.ControlURL, AgentID: c.AgentID, Version: version}
	m.status.Targets = append([]Target(nil), c.Allowed...)
	if pair, err := tls.LoadX509KeyPair(c.CertFile, c.KeyFile); err == nil {
		if cert, err := x509.ParseCertificate(pair.Certificate[0]); err == nil {
			m.status.Expires = cert.NotAfter.UTC().Format(time.RFC3339)
		}
	}
	m.mu.Unlock()
	select {
	case m.renewWake <- struct{}{}:
	default:
	}
	ctx, cancel := context.WithCancel(m.ctx)
	m.cancel = cancel
	m.done = make(chan struct{})
	done := m.done
	go func() {
		defer close(done)
		report := func(state, message string, count int) {
			m.mu.Lock()
			defer m.mu.Unlock()
			if m.generation == gen {
				m.status.State = state
				m.status.Message = message
				m.status.Resources = count
			}
		}
		if err := preflight(c); err != nil {
			report("needs_config", "Проверьте конфигурацию, сертификаты и версию frpc", 0)
			return
		}
		observe := func(s Snapshot) {
			m.mu.Lock()
			defer m.mu.Unlock()
			if m.generation == gen {
				m.status.Pending = append([]Resource(nil), s.Pending...)
			}
		}
		if err := runObserved(ctx, c, m.directory, report, observe); err != nil {
			if errors.Is(err, os.ErrPermission) || errors.Is(err, os.ErrNotExist) {
				report("offline", "Проверьте доступ к временной папке и каталогу настроек агента", 0)
			} else {
				report("offline", "Не удалось запустить туннель. Проверьте настройки агента", 0)
			}
		}
	}()
}
func (m *Manager) pointer(name string) string {
	value, err := os.ReadFile(filepath.Join(m.directory, name))
	if err != nil {
		return ""
	}
	s := strings.TrimSpace(string(value))
	if !strings.HasPrefix(s, "cfg-") || strings.ContainsAny(s, "/\\.") {
		return ""
	}
	return s
}
func newManager(ctx context.Context, legacy, directory string) (*Manager, error) {
	if err := os.MkdirAll(directory, 0700); err != nil {
		return nil, err
	}
	info, err := os.Lstat(directory)
	if err != nil || !info.IsDir() || info.Mode()&os.ModeSymlink != 0 {
		return nil, errors.New("неверный каталог состояния")
	}
	if err = os.Chmod(directory, 0700); err != nil {
		return nil, err
	}
	m := &Manager{ctx: ctx, directory: directory, legacy: legacy, frpc: "/usr/local/lib/md-next-private/frpc", renewWake: make(chan struct{}, 1), status: AgentStatus{State: "needs_config", Message: "Вставьте конфиг из панели MD-Next", Version: version}}
	path := legacy
	if current := m.pointer("current"); current != "" {
		path = filepath.Join(directory, current, "agent.json")
	}
	if c, err := loadLocal(path); err == nil {
		m.frpc = c.FRPC
		m.start(c)
	}
	return m, nil
}
func (m *Manager) candidate(b Bundle) (Local, string, error) {
	var empty Local
	if b.Format != 1 {
		return empty, "", errors.New("нужен комплект конфигурации из панели MD-Next")
	}
	path, err := os.MkdirTemp(m.directory, ".candidate-")
	if err != nil {
		return empty, "", err
	}
	if err = os.Chmod(path, 0700); err != nil {
		os.RemoveAll(path)
		return empty, "", err
	}
	ok := false
	defer func() {
		if !ok {
			os.RemoveAll(path)
		}
	}()
	c := b.Config
	c.FRPC = m.frpc
	c.CAFile = filepath.Join(path, "ca.pem")
	c.CertFile = filepath.Join(path, "agent.pem")
	c.KeyFile = filepath.Join(path, "agent.key")
	if err = c.validate(); err != nil {
		return empty, "", err
	}
	for filename, value := range map[string]string{"ca.pem": b.Certificates.CA, "agent.pem": b.Certificates.Certificate, "agent.key": b.Certificates.PrivateKey} {
		if len(value) == 0 || len(value) > 16384 {
			return empty, "", errors.New("неполный комплект сертификатов")
		}
		if err = writeAtomic(filepath.Join(path, filename), []byte(value)); err != nil {
			return empty, "", err
		}
		if err = os.Chmod(filepath.Join(path, filename), 0600); err != nil {
			return empty, "", err
		}
	}
	pair, err := tls.LoadX509KeyPair(c.CertFile, c.KeyFile)
	if err != nil {
		return empty, "", errors.New("сертификат и ключ не соответствуют друг другу")
	}
	cert, err := x509.ParseCertificate(pair.Certificate[0])
	if err != nil || cert.Subject.CommonName != c.AgentID {
		return empty, "", errors.New("сертификат выдан другому агенту")
	}
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM([]byte(b.Certificates.CA)) {
		return empty, "", errors.New("неверный CA")
	}
	if _, err = cert.Verify(x509.VerifyOptions{Roots: roots, KeyUsages: []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth}}); err != nil {
		return empty, "", errors.New("сертификат истёк, ещё не действует или не подтверждён CA")
	}
	data, _ := json.Marshal(c)
	if err = writeAtomic(filepath.Join(path, "agent.json"), data); err != nil {
		return empty, "", err
	}
	if err = os.Chmod(filepath.Join(path, "agent.json"), 0600); err != nil {
		return empty, "", err
	}
	ok = true
	return c, path, nil
}
func (m *Manager) install(b Bundle, validateOnly bool) error {
	m.op.Lock()
	defer m.op.Unlock()
	return m.installLocked(b, validateOnly)
}
func (m *Manager) installLocked(b Bundle, validateOnly bool) error {
	c, path, err := m.candidate(b)
	if err != nil {
		return err
	}
	if validateOnly {
		defer os.RemoveAll(path)
		return nil
	}
	return m.installCandidateLocked(c, path)
}

func (m *Manager) installCandidateLocked(c Local, path string) error {
	final := filepath.Join(m.directory, "cfg-"+randomID())
	c.CAFile = filepath.Join(final, "ca.pem")
	c.CertFile = filepath.Join(final, "agent.pem")
	c.KeyFile = filepath.Join(final, "agent.key")
	data, _ := json.Marshal(c)
	if err := writeAtomic(filepath.Join(path, "agent.json"), data); err != nil {
		os.RemoveAll(path)
		return err
	}
	if err := os.Rename(path, final); err != nil {
		os.RemoveAll(path)
		return err
	}
	path = final
	if err := syncDirectory(m.directory); err != nil {
		return err
	}
	old := m.pointer("current")
	if old != "" {
		if err := writeAtomic(filepath.Join(m.directory, "previous"), []byte(old)); err != nil {
			os.RemoveAll(path)
			return err
		}
	}
	if err := writeAtomic(filepath.Join(m.directory, "current"), []byte(filepath.Base(path))); err != nil {
		if m.pointer("current") != filepath.Base(path) {
			os.RemoveAll(path)
		}
		return err
	}
	if err := writeAtomic(filepath.Join(m.directory, "setup.complete"), []byte("1\n")); err != nil {
		return err
	}
	m.stop()
	m.start(c)
	// Keep current and previous only; never enumerate or delete outside the state directory.
	keep := map[string]bool{filepath.Base(path): true, old: true}
	entries, _ := os.ReadDir(m.directory)
	for _, entry := range entries {
		if entry.IsDir() && strings.HasPrefix(entry.Name(), "cfg-") && !keep[entry.Name()] {
			os.RemoveAll(filepath.Join(m.directory, entry.Name()))
		}
	}
	return nil
}

func (m *Manager) approve(target Target) error {
	m.op.Lock()
	defer m.op.Unlock()
	m.mu.RLock()
	active := m.active
	found := false
	for _, r := range m.status.Pending {
		if target == (Target{r.Address, r.Port}) {
			found = true
		}
	}
	m.mu.RUnlock()
	if active == nil || !found {
		return errors.New("Запрос изменился. Обновите список устройств")
	}
	b := Bundle{Format: 1, Config: *active}
	b.Config.Allowed = append(append([]Target(nil), active.Allowed...), target)
	ca, err := os.ReadFile(active.CAFile)
	if err != nil {
		return err
	}
	cert, err := os.ReadFile(active.CertFile)
	if err != nil {
		return err
	}
	key, err := os.ReadFile(active.KeyFile)
	if err != nil {
		return err
	}
	b.Certificates.CA = string(ca)
	b.Certificates.Certificate = string(cert)
	b.Certificates.PrivateKey = string(key)
	return m.installLocked(b, false)
}

type session struct {
	csrf    string
	expires time.Time
}
type Web struct {
	manager       *Manager
	password      [32]byte
	mu            sync.Mutex
	sessions      map[string]session
	attempts      map[string][]time.Time
	bootstrap     bool
	bootstrapCSRF string
}

func newWeb(manager *Manager) (*Web, error) {
	if !manager.configurationPresent() {
		return &Web{manager: manager, bootstrap: true, bootstrapCSRF: randomID(), sessions: map[string]session{}, attempts: map[string][]time.Time{}}, nil
	}
	file := filepath.Join(manager.directory, "ui-password")
	if _, err := os.Lstat(file); os.IsNotExist(err) {
		if err = os.WriteFile(file, []byte(randomID()), 0600); err != nil {
			return nil, err
		}
		if err = os.Chmod(file, 0600); err != nil {
			return nil, err
		}
	}
	if err := privateFile(file); err != nil {
		return nil, err
	}
	data, err := os.ReadFile(file)
	if err != nil || len(strings.TrimSpace(string(data))) < 12 {
		return nil, errors.New("неверный пароль веб-интерфейса")
	}
	return &Web{manager: manager, password: sha256.Sum256([]byte(strings.TrimSpace(string(data)))), sessions: map[string]session{}, attempts: map[string][]time.Time{}}, nil
}
func jsonResponse(w http.ResponseWriter, status int, value any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	json.NewEncoder(w).Encode(value)
}
func (h *Web) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	w.Header().Set("Referrer-Policy", "no-referrer")
	w.Header().Set("X-Frame-Options", "DENY")
	if r.Method == "POST" {
		origin := "http://" + r.Host
		if r.TLS != nil {
			origin = "https://" + r.Host
		}
		if r.Header.Get("Origin") != origin {
			jsonResponse(w, 403, map[string]string{"error": "Проверка источника запроса не пройдена"})
			return
		}
	}
	if r.URL.Path == "/" && r.Method == "GET" {
		nonce := randomID()
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		w.Header().Set("Content-Security-Policy", "default-src 'self'; script-src 'nonce-"+nonce+"'; style-src 'unsafe-inline'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'")
		io.WriteString(w, strings.ReplaceAll(webHTML, "{{nonce}}", nonce))
		return
	}
	if h.handleBootstrap(w, r) {
		return
	}
	if r.URL.Path == "/api/login" && r.Method == "POST" {
		h.mu.Lock()
		now := time.Now()
		recent := []time.Time{}
		for _, at := range h.attempts["login"] {
			if now.Sub(at) < time.Minute {
				recent = append(recent, at)
			}
		}
		if len(recent) >= 10 {
			h.mu.Unlock()
			jsonResponse(w, 429, map[string]string{"error": "Подождите минуту перед повтором"})
			return
		}
		h.attempts["login"] = append(recent, now)
		h.mu.Unlock()
		var input struct {
			Password string `json:"password"`
		}
		if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 4096)).Decode(&input); err != nil {
			jsonResponse(w, 400, map[string]string{"error": "Неверный запрос"})
			return
		}
		sum := sha256.Sum256([]byte(input.Password))
		if subtle.ConstantTimeCompare(sum[:], h.password[:]) != 1 {
			jsonResponse(w, 401, map[string]string{"error": "Неверный пароль"})
			return
		}
		token, csrf := randomID(), randomID()
		h.mu.Lock()
		for key, s := range h.sessions {
			if now.After(s.expires) {
				delete(h.sessions, key)
			}
		}
		if len(h.sessions) >= 16 {
			h.sessions = map[string]session{}
		}
		h.sessions[token] = session{csrf, now.Add(8 * time.Hour)}
		h.mu.Unlock()
		http.SetCookie(w, &http.Cookie{Name: "md_agent_session", Value: token, Path: "/", HttpOnly: true, Secure: r.TLS != nil, SameSite: http.SameSiteStrictMode, MaxAge: 28800})
		jsonResponse(w, 200, map[string]string{"csrf": csrf})
		return
	}
	cookie, err := r.Cookie("md_agent_session")
	if err != nil {
		jsonResponse(w, 401, map[string]string{"error": "Войдите в интерфейс агента"})
		return
	}
	h.mu.Lock()
	s, ok := h.sessions[cookie.Value]
	h.mu.Unlock()
	if !ok || time.Now().After(s.expires) {
		jsonResponse(w, 401, map[string]string{"error": "Сеанс завершён"})
		return
	}
	if r.Method == "POST" && (r.Header.Get("X-CSRF-Token") == "" || r.Header.Get("X-CSRF-Token") != s.csrf) {
		jsonResponse(w, 403, map[string]string{"error": "Обновите страницу"})
		return
	}
	if r.URL.Path == "/api/status" && r.Method == "GET" {
		h.manager.mu.RLock()
		status := h.manager.status
		h.manager.mu.RUnlock()
		status.CSRF = s.csrf
		jsonResponse(w, 200, status)
		return
	}
	if r.URL.Path == "/api/reconnect" && r.Method == "POST" {
		h.manager.op.Lock()
		defer h.manager.op.Unlock()
		h.manager.mu.RLock()
		active := h.manager.active
		h.manager.mu.RUnlock()
		if active == nil || preflight(*active) != nil {
			jsonResponse(w, 409, map[string]string{"error": "Сначала загрузите действующий конфиг"})
			return
		}
		h.manager.stop()
		h.manager.start(*active)
		jsonResponse(w, 200, map[string]string{"message": "Переподключаем агент"})
		return
	}
	if r.URL.Path == "/api/targets/approve" && r.Method == "POST" {
		var target Target
		decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1024))
		decoder.DisallowUnknownFields()
		if err := decoder.Decode(&target); err != nil {
			jsonResponse(w, 400, map[string]string{"error": "Неверный адрес устройства"})
			return
		}
		if err := decoder.Decode(new(any)); err != io.EOF {
			jsonResponse(w, 400, map[string]string{"error": "Лишние данные"})
			return
		}
		if err := h.manager.approve(target); err != nil {
			jsonResponse(w, 409, map[string]string{"error": err.Error()})
			return
		}
		jsonResponse(w, 200, map[string]string{"message": "Устройство разрешено. Агент переподключается"})
		return
	}
	if (r.URL.Path == "/api/config" || r.URL.Path == "/api/validate") && r.Method == "POST" {
		var bundle Bundle
		decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 65536))
		decoder.DisallowUnknownFields()
		if err := decoder.Decode(&bundle); err != nil {
			jsonResponse(w, 400, map[string]string{"error": "Вставьте полный JSON-конфиг из панели"})
			return
		}
		if err := decoder.Decode(new(any)); err != io.EOF {
			jsonResponse(w, 400, map[string]string{"error": "Лишние данные после конфига"})
			return
		}
		if err := h.manager.install(bundle, r.URL.Path == "/api/validate"); err != nil {
			jsonResponse(w, 400, map[string]string{"error": err.Error()})
			return
		}
		jsonResponse(w, 200, map[string]string{"message": map[bool]string{true: "Конфиг проверен", false: "Конфиг сохранён. Агент переподключается"}[r.URL.Path == "/api/validate"]})
		return
	}
	if r.URL.Path == "/api/logout" && r.Method == "POST" {
		h.mu.Lock()
		delete(h.sessions, cookie.Value)
		h.mu.Unlock()
		jsonResponse(w, 200, map[string]bool{"ok": true})
		return
	}
	jsonResponse(w, 404, map[string]string{"error": "Страница не найдена"})
}
func serveWeb(ctx context.Context, address, legacy, directory string) error {
	local, cancel := context.WithCancel(ctx)
	manager, err := newManager(local, legacy, directory)
	if err != nil {
		cancel()
		return err
	}
	defer func() { cancel(); manager.close() }()
	go manager.renewLoop()
	handler, err := newWeb(manager)
	if err != nil {
		return err
	}
	server := &http.Server{Addr: address, Handler: handler, ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 10 * time.Second, WriteTimeout: 15 * time.Second, IdleTimeout: 30 * time.Second, MaxHeaderBytes: 8192}
	go func() {
		<-ctx.Done()
		shutdown, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		defer cancel()
		server.Shutdown(shutdown)
	}()
	if err = server.ListenAndServe(); err != http.ErrServerClosed {
		return err
	}
	return nil
}
