package main

import (
	"bytes"
	"encoding/json"
	"io"
	"net/http"
	"net/http/cookiejar"
	"net/http/httptest"
	"os"
	"path/filepath"
	"sync"
	"testing"
)

func TestFirstSetupHasNoPasswordUntilConfigurationAndCannotReopen(t *testing.T) {
	m := testManager(t)
	h, err := newWeb(m)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = os.Stat(filepath.Join(m.directory, "ui-password")); !os.IsNotExist(err) {
		t.Fatal("password created before setup")
	}
	s := httptest.NewServer(h)
	defer s.Close()
	jar, _ := cookiejar.New(nil)
	client := &http.Client{Jar: jar}
	request := func(method, path string, data []byte, csrf string) (int, []byte) {
		req, _ := http.NewRequest(method, s.URL+path, bytes.NewReader(data))
		req.Header.Set("Origin", s.URL)
		req.Header.Set("X-CSRF-Token", csrf)
		res, err := client.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		defer res.Body.Close()
		body, _ := io.ReadAll(res.Body)
		return res.StatusCode, body
	}
	code, data := request("GET", "/api/status", nil, "")
	var status struct {
		Setup bool   `json:"setup_required"`
		CSRF  string `json:"csrf"`
	}
	json.Unmarshal(data, &status)
	if code != 200 || !status.Setup || status.CSRF == "" {
		t.Fatal("first setup unavailable")
	}
	body, _ := json.Marshal(map[string]any{"config": testBundle(t, false), "password": "new-private-password", "confirmation": "new-private-password"})
	if code, _ = request("POST", "/api/setup", body, ""); code != 403 {
		t.Fatal("setup accepted without CSRF")
	}
	if code, _ = request("POST", "/api/setup", body, status.CSRF); code != 200 {
		t.Fatal("valid setup rejected")
	}
	if m.pointer("current") == "" {
		t.Fatal("setup did not persist configuration")
	}
	stored, err := os.ReadFile(filepath.Join(m.directory, "ui-password"))
	if err != nil || !bytes.Equal(bytes.TrimSpace(stored), []byte("new-private-password")) {
		t.Fatal("chosen password not saved")
	}
	if code, _ = request("POST", "/api/setup", body, status.CSRF); code != 409 {
		t.Fatal("setup reopened")
	}
	if code, _ = request("GET", "/api/status", nil, ""); code != 200 {
		t.Fatal("setup session not established")
	}
	// Even loss of all current pointers must not reset a completed setup.
	m.stop()
	m.mu.Lock()
	m.active = nil
	m.mu.Unlock()
	os.Remove(filepath.Join(m.directory, "current"))
	os.Remove(filepath.Join(m.directory, "previous"))
	reopened, err := newWeb(m)
	if err != nil {
		t.Fatal(err)
	}
	if reopened.bootstrap {
		t.Fatal("completed setup lost protection")
	}
	r := httptest.NewRecorder()
	reopened.ServeHTTP(r, httptest.NewRequest("GET", "http://192.168.1.102/api/status", nil))
	if r.Code != 401 {
		t.Fatal("protected instance exposed status")
	}
}

func TestInterruptedSetupNeverReopensAndConcurrentClaimHasOneWinner(t *testing.T) {
	m := testManager(t)
	h, err := newWeb(m)
	if err != nil {
		t.Fatal(err)
	}
	csrf := h.bootstrapCSRF
	bundle := testBundle(t, false)
	var wg sync.WaitGroup
	codes := make(chan int, 2)
	for _, password := range []string{"first-owner-password", "second-owner-password"} {
		wg.Add(1)
		go func(password string) {
			defer wg.Done()
			body, _ := json.Marshal(map[string]any{"config": bundle, "password": password, "confirmation": password})
			req := httptest.NewRequest("POST", "http://192.168.1.102:18081/api/setup", bytes.NewReader(body))
			req.Header.Set("Origin", "http://192.168.1.102:18081")
			req.Header.Set("X-CSRF-Token", csrf)
			response := httptest.NewRecorder()
			h.ServeHTTP(response, req)
			codes <- response.Code
		}(password)
	}
	wg.Wait()
	close(codes)
	winners := 0
	for code := range codes {
		if code == 200 {
			winners++
		} else if code != 409 {
			t.Fatalf("unexpected claim status %d", code)
		}
	}
	if winners != 1 {
		t.Fatal("first setup has multiple owners")
	}
	if err := writeAtomic(filepath.Join(m.directory, "setup.started"), []byte("1\n")); err != nil {
		t.Fatal(err)
	}
	m.close()
	m.mu.Lock()
	m.active = nil
	m.mu.Unlock()
	for _, name := range []string{"current", "previous", "setup.complete"} {
		os.Remove(filepath.Join(m.directory, name))
	}
	entries, _ := os.ReadDir(m.directory)
	for _, entry := range entries {
		if entry.IsDir() {
			os.RemoveAll(filepath.Join(m.directory, entry.Name()))
		}
	}
	reopened, err := newWeb(m)
	if err != nil || reopened.bootstrap {
		t.Fatal("interrupted setup reopened without password")
	}
}

func TestFirstSetupRejectsPublicHostRebindingAndLeavesDataUntouched(t *testing.T) {
	m := testManager(t)
	h, err := newWeb(m)
	if err != nil {
		t.Fatal(err)
	}
	for _, host := range []string{"evil.example.com", "8.8.8.8:18080", "[2001:4860:4860::8888]:18080"} {
		r := httptest.NewRecorder()
		req := httptest.NewRequest("GET", "http://"+host+"/api/status", nil)
		h.ServeHTTP(r, req)
		if r.Code != 403 {
			t.Fatal("public bootstrap host accepted")
		}
	}
	for _, host := range []string{"192.168.1.102:18081", "127.0.0.1:18080", "[::1]:18080", "nas.local:18080"} {
		if !localSetupHost(host) {
			t.Fatal("local bootstrap host rejected")
		}
	}
	if m.pointer("current") != "" {
		t.Fatal("rejected request changed configuration")
	}
}

func TestLegacyGeneratedPasswordWithoutConfigurationAllowsFirstSetup(t *testing.T) {
	m := testManager(t)
	if err := writeAtomic(filepath.Join(m.directory, "ui-password"), []byte("old-automatically-generated-password")); err != nil {
		t.Fatal(err)
	}
	h, err := newWeb(m)
	if err != nil || !h.bootstrap {
		t.Fatal("empty legacy installation did not offer first setup")
	}
	if err := os.WriteFile(m.legacy, []byte("damaged JSON"), 0600); err != nil {
		t.Fatal(err)
	}
	h, err = newWeb(m)
	if err != nil || h.bootstrap {
		t.Fatal("damaged legacy configuration opened bootstrap")
	}
}
