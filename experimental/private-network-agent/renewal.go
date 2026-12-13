package main

import (
	"bytes"
	"context"
	"crypto/ecdsa"
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"net/http"
	"net/url"
	"os"
	"time"
)

type certificateRequest struct {
	AgentID     string `json:"agent_id"`
	Timestamp   int64  `json:"timestamp"`
	Nonce       string `json:"nonce"`
	Certificate string `json:"certificate"`
	Signature   string `json:"signature"`
}
type certificateReply struct {
	CA          string `json:"ca_pem"`
	Certificate string `json:"certificate_pem"`
	Expires     string `json:"expires_at"`
	CheckAfter  int    `json:"check_after_seconds"`
}

func renewalClient() *http.Client {
	// This endpoint uses the panel's ordinary publicly trusted HTTPS identity.
	// Expired private credentials never disable TLS verification here.
	return &http.Client{Timeout: 15 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
		Transport: &http.Transport{TLSClientConfig: &tls.Config{MinVersion: tls.VersionTLS12}}}
}

func renewalURL(c Local) (string, error) {
	u, err := url.Parse(c.ControlURL)
	if err != nil || u.Scheme != "https" || u.Hostname() == "" {
		return "", errors.New("неверный адрес панели")
	}
	return (&url.URL{Scheme: "https", Host: net.JoinHostPort(u.Hostname(), "443"), Path: "/api/v1/private-networks/agent/renew"}).String(), nil
}

func requestCertificate(ctx context.Context, h *http.Client, c Local, now time.Time) (certificateReply, error) {
	var reply certificateReply
	if err := privateFile(c.KeyFile); err != nil {
		return reply, errors.New("не удалось прочитать ключ агента")
	}
	pair, err := tls.LoadX509KeyPair(c.CertFile, c.KeyFile)
	if err != nil {
		return reply, errors.New("не удалось прочитать сертификат агента")
	}
	key, ok := pair.PrivateKey.(*ecdsa.PrivateKey)
	if !ok {
		return reply, errors.New("нужен ключ ECDSA агента")
	}
	certificate, err := os.ReadFile(c.CertFile)
	if err != nil {
		return reply, err
	}
	var nonce [24]byte
	if _, err = rand.Read(nonce[:]); err != nil {
		return reply, errors.New("нет источника случайных данных")
	}
	body := certificateRequest{AgentID: c.AgentID, Timestamp: now.Unix(), Nonce: hex.EncodeToString(nonce[:]), Certificate: string(certificate)}
	message := fmt.Sprintf("MDNEXT-CERT-RENEW/1\n%s\n%d\n%s", body.AgentID, body.Timestamp, body.Nonce)
	digest := sha256.Sum256([]byte(message))
	signature, err := ecdsa.SignASN1(rand.Reader, key, digest[:])
	if err != nil {
		return reply, errors.New("не удалось подтвердить ключ агента")
	}
	body.Signature = base64.RawURLEncoding.EncodeToString(signature)
	payload, _ := json.Marshal(body)
	address, err := renewalURL(c)
	if err != nil {
		return reply, err
	}
	req, err := http.NewRequestWithContext(ctx, "POST", address, bytes.NewReader(payload))
	if err != nil {
		return reply, err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Authorization", "Bearer "+c.Credential)
	response, err := h.Do(req)
	if err != nil {
		return reply, errors.New("HTTPS панели недоступен; проверьте сеть и время NAS")
	}
	defer response.Body.Close()
	if response.StatusCode != 200 {
		if response.StatusCode == 404 {
			return reply, errors.New("для автопродления нужно обновить серверную часть панели")
		}
		if response.StatusCode == 400 {
			return reply, errors.New("продление отклонено; проверьте время NAS")
		}
		if response.StatusCode == 401 || response.StatusCode == 403 {
			return reply, errors.New("продление не разрешено; проверьте регистрацию агента")
		}
		return reply, errors.New("панель временно не может продлить сертификат")
	}
	if err = decode(response.Body, &reply); err != nil {
		return reply, errors.New("неверный ответ продления")
	}
	if len(reply.CA) > 16384 || len(reply.Certificate) > 8192 || len(reply.CA) == 0 || len(reply.Certificate) == 0 {
		return reply, errors.New("неполный ответ продления")
	}
	cert, err := tls.X509KeyPair([]byte(reply.Certificate), mustReadKey(c.KeyFile))
	if err != nil {
		return reply, errors.New("новый сертификат не соответствует ключу агента")
	}
	leaf, err := x509.ParseCertificate(cert.Certificate[0])
	if err != nil || leaf.Subject.CommonName != c.AgentID {
		return reply, errors.New("сертификат выдан другому агенту")
	}
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM([]byte(reply.CA)) {
		return reply, errors.New("неверный центр сертификации")
	}
	if _, err = leaf.Verify(x509.VerifyOptions{Roots: roots, KeyUsages: []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth}}); err != nil {
		return reply, errors.New("новый сертификат не прошёл проверку")
	}
	return reply, nil
}

func mustReadKey(path string) []byte { data, _ := os.ReadFile(path); return data }

func (m *Manager) renewOnce(ctx context.Context, h *http.Client) time.Duration {
	m.op.Lock()
	defer m.op.Unlock()
	m.mu.RLock()
	active := m.active
	m.mu.RUnlock()
	if active == nil {
		return time.Minute
	}
	c := *active
	reply, err := requestCertificate(ctx, h, c, time.Now())
	if err == nil {
		oldCert, e1 := os.ReadFile(c.CertFile)
		oldCA, e2 := os.ReadFile(c.CAFile)
		if e1 != nil || e2 != nil {
			err = errors.New("не удалось прочитать текущие сертификаты")
		} else if !bytes.Equal(bytes.TrimSpace(oldCert), bytes.TrimSpace([]byte(reply.Certificate))) || !bytes.Equal(bytes.TrimSpace(oldCA), bytes.TrimSpace([]byte(reply.CA))) {
			key, e := os.ReadFile(c.KeyFile)
			if e != nil {
				err = errors.New("не удалось прочитать ключ агента")
			} else {
				b := Bundle{Format: 1, Config: c}
				b.Certificates.CA = reply.CA
				b.Certificates.Certificate = reply.Certificate
				b.Certificates.PrivateKey = string(key)
				err = m.installLocked(b, false)
			}
		}
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	if err != nil {
		m.status.Renewal = "Не удалось продлить: " + err.Error()
		return 5 * time.Minute
	}
	m.status.Renewal = "Автоматическое продление включено"
	m.status.RenewalChecked = time.Now().UTC().Format(time.RFC3339)
	delay := time.Duration(reply.CheckAfter) * time.Second
	if delay < time.Hour || delay > 24*time.Hour {
		delay = 24 * time.Hour
	}
	return delay
}

func (m *Manager) renewLoop() {
	h := renewalClient()
	defer h.CloseIdleConnections()
	timer := time.NewTimer(0)
	defer timer.Stop()
	for {
		select {
		case <-m.ctx.Done():
			return
		case <-timer.C:
		case <-m.renewWake:
		}
		if m.ctx.Err() != nil {
			return
		}
		delay := m.renewOnce(m.ctx, h)
		select {
		case <-m.renewWake:
		default:
		}
		if !timer.Stop() {
			select {
			case <-timer.C:
			default:
			}
		}
		timer.Reset(delay)
	}
}
