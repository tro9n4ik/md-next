package main

import (
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/base64"
	"encoding/json"
	"encoding/pem"
	"fmt"
	"math/big"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func renewalFixture(t *testing.T) (*Manager, Local, Bundle) {
	t.Helper()
	m := testManager(t)
	b := testBundle(t, false)
	if err := m.install(b, false); err != nil {
		t.Fatal(err)
	}
	m.mu.RLock()
	c := *m.active
	m.mu.RUnlock()
	return m, c, b
}

func renewalReply(t *testing.T, b Bundle) certificateReply {
	t.Helper()
	block, _ := pem.Decode([]byte(b.Certificates.PrivateKey))
	raw, err := x509.ParsePKCS8PrivateKey(block.Bytes)
	if err != nil {
		t.Fatal(err)
	}
	key := raw.(*ecdsa.PrivateKey)
	caKey, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	ca := &x509.Certificate{SerialNumber: big.NewInt(110), Subject: pkix.Name{CommonName: "New CA"}, NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(365 * 24 * time.Hour), IsCA: true, BasicConstraintsValid: true, KeyUsage: x509.KeyUsageCertSign}
	caDER, err := x509.CreateCertificate(rand.Reader, ca, ca, &caKey.PublicKey, caKey)
	if err != nil {
		t.Fatal(err)
	}
	leaf := &x509.Certificate{SerialNumber: big.NewInt(111), Subject: pkix.Name{CommonName: b.Config.AgentID}, NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(90 * 24 * time.Hour), ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth}, KeyUsage: x509.KeyUsageDigitalSignature}
	der, err := x509.CreateCertificate(rand.Reader, leaf, ca, &key.PublicKey, caKey)
	if err != nil {
		t.Fatal(err)
	}
	return certificateReply{CA: string(pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: caDER})), Certificate: string(pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der})), Expires: leaf.NotAfter.UTC().Format(time.RFC3339), CheckAfter: 86400}
}

func renewalTestClient(t *testing.T, server *httptest.Server) *http.Client {
	t.Helper()
	h := server.Client()
	transport := h.Transport.(*http.Transport).Clone()
	transport.DialContext = func(ctx context.Context, network, address string) (net.Conn, error) {
		return (&net.Dialer{}).DialContext(ctx, network, server.Listener.Addr().String())
	}
	h.Transport = transport
	h.Timeout = 3 * time.Second
	h.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	return h
}

func TestRenewalProvesOldKeyAndPreservesLocalPolicy(t *testing.T) {
	m, c, b := renewalFixture(t)
	reply := renewalReply(t, b)
	requests := 0
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests++
		if r.URL.Path != "/api/v1/private-networks/agent/renew" || r.Header.Get("Authorization") != "Bearer "+c.Credential {
			t.Error("wrong renewal identity")
		}
		var body certificateRequest
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			t.Error(err)
			w.WriteHeader(400)
			return
		}
		certBlock, _ := pem.Decode([]byte(body.Certificate))
		cert, err := x509.ParseCertificate(certBlock.Bytes)
		if err != nil {
			t.Error(err)
			return
		}
		message := fmt.Sprintf("MDNEXT-CERT-RENEW/1\n%s\n%d\n%s", body.AgentID, body.Timestamp, body.Nonce)
		digest := sha256.Sum256([]byte(message))
		signature, _ := base64.RawURLEncoding.DecodeString(body.Signature)
		if !ecdsa.VerifyASN1(cert.PublicKey.(*ecdsa.PublicKey), digest[:], signature) {
			t.Error("proof of key possession invalid")
		}
		json.NewEncoder(w).Encode(reply)
	}))
	defer server.Close()
	c.ControlURL = "https://127.0.0.1:17443/v1/config"
	m.mu.Lock()
	m.active = &c
	m.mu.Unlock()
	h := renewalTestClient(t, server)
	beforeKey, _ := os.ReadFile(c.KeyFile)
	before := m.pointer("current")
	if delay := m.renewOnce(context.Background(), h); delay != 24*time.Hour {
		t.Fatal("renewal failed")
	}
	if m.pointer("current") == before {
		t.Fatal("new certificate not committed")
	}
	m.mu.RLock()
	after := *m.active
	m.mu.RUnlock()
	afterKey, _ := os.ReadFile(after.KeyFile)
	if sha256.Sum256(beforeKey) != sha256.Sum256(afterKey) || len(after.Allowed) != len(c.Allowed) || after.Credential != c.Credential || after.ControlURL != c.ControlURL {
		t.Fatal("renewal changed identity or local policy")
	}
	pair, err := tls.LoadX509KeyPair(after.CertFile, after.KeyFile)
	if err != nil {
		t.Fatal(err)
	}
	cert, _ := x509.ParseCertificate(pair.Certificate[0])
	if time.Until(cert.NotAfter) < 80*24*time.Hour {
		t.Fatal("short renewed certificate")
	}
	before = m.pointer("current")
	m.renewOnce(context.Background(), h)
	if m.pointer("current") != before || requests != 2 {
		t.Fatal("unchanged reply restarted the manager")
	}
	if _, err = os.Stat(filepath.Join(m.directory, "previous")); err != nil {
		t.Fatal("previous generation missing")
	}
}

func TestRenewalNeverDisablesTLSVerificationOrUsesEnvironmentProxy(t *testing.T) {
	h := renewalClient()
	defer h.CloseIdleConnections()
	tr := h.Transport.(*http.Transport)
	if tr.TLSClientConfig.InsecureSkipVerify || tr.Proxy != nil || tr.TLSClientConfig.MinVersion < tls.VersionTLS12 {
		t.Fatal("insecure renewal transport")
	}
	_, c, _ := renewalFixture(t)
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { t.Error("untrusted server accepted") }))
	defer server.Close()
	c.ControlURL = "https://127.0.0.1:17443/v1/config"
	tr.DialContext = func(ctx context.Context, network, address string) (net.Conn, error) {
		return (&net.Dialer{}).DialContext(ctx, network, server.Listener.Addr().String())
	}
	if _, err := requestCertificate(context.Background(), h, c, time.Now()); err == nil {
		t.Fatal("untrusted public HTTPS accepted")
	}
}
