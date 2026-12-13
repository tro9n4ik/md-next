package main

import (
	"crypto/sha256"
	"crypto/subtle"
	"net"
	"net/http"
	"net/netip"
	"os"
	"path/filepath"
	"strings"
	"time"
)

func (m *Manager) configurationPresent() bool {
	m.mu.RLock()
	active := m.active
	m.mu.RUnlock()
	if active != nil {
		return true
	}
	for _, name := range []string{filepath.Join(m.directory, "current"), filepath.Join(m.directory, "previous"), filepath.Join(m.directory, "setup.complete"), filepath.Join(m.directory, "setup.started"), m.legacy} {
		if name == "" {
			continue
		}
		if _, err := os.Lstat(name); err == nil || !os.IsNotExist(err) {
			return true
		}
	}
	entries, err := os.ReadDir(m.directory)
	if err != nil {
		return true
	}
	for _, entry := range entries {
		if strings.HasPrefix(entry.Name(), "cfg-") {
			return true
		}
	}
	return false
}

func localSetupHost(host string) bool {
	if value, _, err := net.SplitHostPort(host); err == nil {
		host = value
	}
	host = strings.TrimSuffix(strings.Trim(host, "[]"), ".")
	if ip, err := netip.ParseAddr(host); err == nil {
		return ip.IsPrivate() || ip.IsLoopback()
	}
	return host == "localhost" || strings.HasSuffix(strings.ToLower(host), ".local")
}

func (h *Web) handleBootstrap(w http.ResponseWriter, r *http.Request) bool {
	h.mu.Lock()
	enabled := h.bootstrap
	csrf := h.bootstrapCSRF
	h.mu.Unlock()
	if !enabled {
		if r.URL.Path == "/api/setup" {
			jsonResponse(w, 409, map[string]string{"error": "Первичная настройка уже завершена"})
			return true
		}
		return false
	}
	if !localSetupHost(r.Host) {
		jsonResponse(w, 403, map[string]string{"error": "Первая настройка доступна только по локальному адресу NAS"})
		return true
	}
	if r.URL.Path == "/api/status" && r.Method == "GET" {
		jsonResponse(w, 200, map[string]any{"setup_required": true, "csrf": csrf, "version": version})
		return true
	}
	if r.URL.Path != "/api/setup" || r.Method != "POST" {
		jsonResponse(w, 403, map[string]string{"error": "Сначала импортируйте конфиг и создайте пароль"})
		return true
	}
	if r.Header.Get("X-CSRF-Token") == "" || r.Header.Get("X-CSRF-Token") != csrf {
		jsonResponse(w, 403, map[string]string{"error": "Обновите страницу настройки"})
		return true
	}
	var input struct {
		Config       Bundle `json:"config"`
		Password     string `json:"password"`
		Confirmation string `json:"confirmation"`
	}
	if err := decode(http.MaxBytesReader(w, r.Body, 65536), &input); err != nil {
		jsonResponse(w, 400, map[string]string{"error": "Нужен полный JSON из панели и новый пароль"})
		return true
	}
	if len(input.Password) < 12 || len(input.Password) > 128 || input.Password != strings.TrimSpace(input.Password) || subtle.ConstantTimeCompare([]byte(input.Password), []byte(input.Confirmation)) != 1 {
		jsonResponse(w, 400, map[string]string{"error": "Задайте одинаковый пароль от 12 до 128 символов без пробелов по краям"})
		return true
	}
	h.manager.op.Lock()
	defer h.manager.op.Unlock()
	h.mu.Lock()
	defer h.mu.Unlock()
	if !h.bootstrap {
		jsonResponse(w, 409, map[string]string{"error": "Первичная настройка уже завершена"})
		return true
	}
	now := time.Now()
	recent := []time.Time{}
	for _, t := range h.attempts["setup"] {
		if now.Sub(t) < time.Minute {
			recent = append(recent, t)
		}
	}
	if len(recent) >= 10 {
		jsonResponse(w, 429, map[string]string{"error": "Подождите минуту перед повтором"})
		return true
	}
	h.attempts["setup"] = append(recent, now)
	c, path, err := h.manager.candidate(input.Config)
	if err != nil {
		jsonResponse(w, 400, map[string]string{"error": "Конфиг или сертификаты не прошли проверку"})
		return true
	}
	// Durable fail-closed marker: a power loss between saving the password and
	// publishing the configuration must never reopen unauthenticated setup.
	if err = writeAtomic(filepath.Join(h.manager.directory, "setup.started"), []byte("1\n")); err != nil {
		os.RemoveAll(path)
		jsonResponse(w, 500, map[string]string{"error": "Не удалось сохранить настройку. Проверьте каталог management"})
		return true
	}
	if err = writeAtomic(filepath.Join(h.manager.directory, "ui-password"), []byte(input.Password+"\n")); err != nil {
		os.RemoveAll(path)
		jsonResponse(w, 500, map[string]string{"error": "Не удалось сохранить пароль. Проверьте права каталога management"})
		return true
	}
	h.password = sha256.Sum256([]byte(input.Password))
	h.bootstrap = false
	h.bootstrapCSRF = ""
	if err = h.manager.installCandidateLocked(c, path); err != nil {
		jsonResponse(w, 500, map[string]string{"error": "Войдите с выбранным паролем и повторите импорт конфигурации"})
		return true
	}
	token, next := randomID(), randomID()
	h.sessions[token] = session{next, now.Add(8 * time.Hour)}
	http.SetCookie(w, &http.Cookie{Name: "md_agent_session", Value: token, Path: "/", HttpOnly: true, Secure: r.TLS != nil, SameSite: http.SameSiteStrictMode, MaxAge: 28800})
	jsonResponse(w, 200, map[string]string{"csrf": next, "message": "Настройка сохранена. Агент подключается"})
	return true
}
