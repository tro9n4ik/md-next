package main

import (
	"bytes"
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/json"
	"encoding/pem"
	"io"
	"math/big"
	"net/http"
	"net/http/cookiejar"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func testBundle(t *testing.T, expired bool) Bundle {
	t.Helper()
	var b Bundle
	b.Format = 1
	b.Config = local()
	b.Config.AgentID = "0123456789abcdef0123456789abcdef"
	b.Config.Credential = strings.Repeat("a", 48)
	b.Config.TunnelToken = strings.Repeat("b", 48)
	b.Config.ControlURL = "https://panel.example.com/v1/config"
	b.Config.RelayHost = "panel.example.com"
	b.Config.RelayName = "panel.example.com"
	key, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	ca := &x509.Certificate{SerialNumber: big.NewInt(1), Subject: pkix.Name{CommonName: "Test CA"}, NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(48 * time.Hour), IsCA: true, BasicConstraintsValid: true, KeyUsage: x509.KeyUsageCertSign}
	der, err := x509.CreateCertificate(rand.Reader, ca, ca, &key.PublicKey, key)
	if err != nil {
		t.Fatal(err)
	}
	b.Certificates.CA = string(pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der}))
	clientKey, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	cert := &x509.Certificate{SerialNumber: big.NewInt(2), Subject: pkix.Name{CommonName: b.Config.AgentID}, NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(time.Hour), ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth}, KeyUsage: x509.KeyUsageDigitalSignature}
	if expired {
		cert.NotBefore = time.Now().Add(-48 * time.Hour)
		cert.NotAfter = time.Now().Add(-time.Hour)
	}
	der, err = x509.CreateCertificate(rand.Reader, cert, ca, &clientKey.PublicKey, key)
	if err != nil {
		t.Fatal(err)
	}
	b.Certificates.Certificate = string(pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der}))
	raw, _ := x509.MarshalPKCS8PrivateKey(clientKey)
	b.Certificates.PrivateKey = string(pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: raw}))
	return b
}
func testManager(t *testing.T) *Manager {
	t.Helper()
	ctx, cancel := context.WithCancel(context.Background())
	m, err := newManager(ctx, filepath.Join(t.TempDir(), "broken.json"), t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	m.frpc = filepath.Join(t.TempDir(), "frpc")
	t.Cleanup(func() { cancel(); m.stop() })
	return m
}
func TestManagedConfigValidationIsAtomic(t *testing.T) {
	m := testManager(t)
	b := testBundle(t, false)
	if err := m.install(b, true); err != nil {
		t.Fatal(err)
	}
	if m.pointer("current") != "" {
		t.Fatal("validation changed active config")
	}
	if err := m.install(b, false); err != nil {
		t.Fatal(err)
	}
	before := m.pointer("current")
	if before == "" {
		t.Fatal("config not saved")
	}
	c, err := loadLocal(filepath.Join(m.directory, before, "agent.json"))
	if err != nil || c.FRPC != m.frpc {
		t.Fatal(err)
	}
	expired := testBundle(t, true)
	if m.install(expired, false) == nil {
		t.Fatal("expired certificate accepted")
	}
	if m.pointer("current") != before {
		t.Fatal("invalid config replaced active config")
	}
}

func TestApproveOnlyPendingAddressAndPersist(t *testing.T) {
	m := testManager(t)
	if err := m.install(testBundle(t, false), false); err != nil {
		t.Fatal(err)
	}
	before := m.pointer("current")
	target := Target{"192.168.1.50", 80}
	if m.approve(target) == nil {
		t.Fatal("arbitrary local target accepted")
	}
	m.mu.Lock()
	m.status.Pending = []Resource{{2, target.Address, target.Port, 18001}}
	m.mu.Unlock()
	if err := m.approve(target); err != nil {
		t.Fatal(err)
	}
	if m.pointer("current") == before {
		t.Fatal("approval not persisted")
	}
	c, err := loadLocal(filepath.Join(m.directory, m.pointer("current"), "agent.json"))
	if err != nil {
		t.Fatal(err)
	}
	found := false
	for _, v := range c.Allowed {
		if v == target {
			found = true
		}
	}
	if !found {
		t.Fatal("approved target lost")
	}
}
func TestWebAuthCSRFAndBrokenConfigRecovery(t *testing.T) {
	m := testManager(t)
	if err := os.WriteFile(m.legacy, []byte("broken config"), 0600); err != nil {
		t.Fatal(err)
	}
	web, err := newWeb(m)
	if err != nil {
		t.Fatal(err)
	}
	ts := httptest.NewServer(web)
	defer ts.Close()
	jar, _ := cookiejar.New(nil)
	client := &http.Client{Jar: jar}
	request := func(method, path string, body []byte, origin, csrf string) (*http.Response, []byte) {
		req, _ := http.NewRequest(method, ts.URL+path, bytes.NewReader(body))
		if origin != "" {
			req.Header.Set("Origin", origin)
		}
		if csrf != "" {
			req.Header.Set("X-CSRF-Token", csrf)
		}
		r, e := client.Do(req)
		if e != nil {
			t.Fatal(e)
		}
		data, _ := io.ReadAll(r.Body)
		r.Body.Close()
		return r, data
	}
	r, _ := request("GET", "/api/status", nil, "", "")
	if r.StatusCode != 401 {
		t.Fatal("unauthenticated status exposed")
	}
	r, data := request("GET", "/", nil, "", "")
	if r.StatusCode != 200 || !bytes.Contains(data, []byte("Домашняя сеть")) {
		t.Fatal("UI unavailable with broken config")
	}
	password, _ := os.ReadFile(filepath.Join(m.directory, "ui-password"))
	login, _ := json.Marshal(map[string]string{"password": string(password)})
	r, _ = request("POST", "/api/login", login, "http://untrusted.example", "")
	if r.StatusCode != 403 {
		t.Fatal("cross origin login accepted")
	}
	r, data = request("POST", "/api/login", login, ts.URL, "")
	if r.StatusCode != 200 {
		t.Fatal(string(data))
	}
	var session map[string]string
	json.Unmarshal(data, &session)
	r, data = request("GET", "/api/status", nil, "", "")
	if r.StatusCode != 200 || bytes.Contains(data, password) || bytes.Contains(data, []byte("private_key")) {
		t.Fatal("secret exposed")
	}
	r, _ = request("POST", "/api/config", []byte(`{}`), ts.URL, "")
	if r.StatusCode != 403 {
		t.Fatal("CSRF accepted")
	}
	r, _ = request("POST", "/api/reconnect", []byte(`{}`), ts.URL, "")
	if r.StatusCode != 403 {
		t.Fatal("reconnect without CSRF accepted")
	}
	r, _ = request("POST", "/api/reconnect", []byte(`{}`), ts.URL, session["csrf"])
	if r.StatusCode != 409 {
		t.Fatal("reconnect without configuration accepted")
	}
	r, _ = request("POST", "/api/config", []byte(`{"format":1}`), ts.URL, session["csrf"])
	if r.StatusCode != 400 {
		t.Fatal("incomplete bundle accepted")
	}
	body, _ := json.Marshal(testBundle(t, false))
	r, data = request("POST", "/api/config", body, ts.URL, session["csrf"])
	if r.StatusCode != 200 {
		t.Fatal(string(data))
	}
	if m.pointer("current") == "" {
		t.Fatal("UI did not save recovery configuration")
	}
}
