package main

import (
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/netip"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"time"
)

type Target struct {
	Address string `json:"address"`
	Port    int    `json:"port"`
}
type Local struct {
	ControlURL  string   `json:"control_url"`
	Credential  string   `json:"credential"`
	AgentID     string   `json:"agent_id"`
	CAFile      string   `json:"ca_file"`
	CertFile    string   `json:"cert_file"`
	KeyFile     string   `json:"key_file"`
	FRPC        string   `json:"frpc"`
	RelayHost   string   `json:"relay_host"`
	RelayPort   int      `json:"relay_port"`
	RelayName   string   `json:"relay_name"`
	TunnelToken string   `json:"tunnel_token"`
	Allowed     []Target `json:"allowed"`
}
type Resource struct {
	ID        int    `json:"id"`
	Address   string `json:"address"`
	Port      int    `json:"port"`
	RelayPort int    `json:"relay_port"`
}
type Snapshot struct {
	Revision     int        `json:"revision"`
	LeaseSeconds int        `json:"lease_seconds"`
	Resources    []Resource `json:"resources"`
	Pending      []Resource `json:"-"`
}

// Validate the full remote proposal, but tunnel only locally approved targets.
func (s Snapshot) approved(c Local) (Snapshot, error) {
	proposal := c
	proposal.Allowed = append([]Target(nil), c.Allowed...)
	for _, r := range s.Resources {
		proposal.Allowed = append(proposal.Allowed, Target{r.Address, r.Port})
	}
	if err := s.validate(proposal); err != nil {
		return s, err
	}
	all := s.Resources
	s.Resources = nil
	for _, r := range all {
		found := false
		for _, t := range c.Allowed {
			if t == (Target{r.Address, r.Port}) {
				found = true
				break
			}
		}
		if found {
			s.Resources = append(s.Resources, r)
		} else {
			s.Pending = append(s.Pending, r)
		}
	}
	return s, s.validate(c)
}

var secretPattern = regexp.MustCompile(`^[A-Za-z0-9_-]{43,128}$`)
var idPattern = regexp.MustCompile(`^[a-f0-9]{32}$`)
var lan = []netip.Prefix{netip.MustParsePrefix("10.0.0.0/8"), netip.MustParsePrefix("172.16.0.0/12"), netip.MustParsePrefix("192.168.0.0/16"), netip.MustParsePrefix("fc00::/7")}

func privateTarget(t Target) bool {
	ip, err := netip.ParseAddr(t.Address)
	if err != nil || ip.Zone() != "" || ip.Is4In6() || t.Port < 1 || t.Port > 65535 {
		return false
	}
	if ip.Is4() {
		b := ip.As4()
		if b[3] == 0 || b[3] == 255 {
			return false
		}
	}
	for _, prefix := range lan {
		if prefix.Contains(ip) {
			return true
		}
	}
	return false
}
func (c Local) validate() error {
	u, err := url.Parse(c.ControlURL)
	if err != nil || u.Scheme != "https" || u.Hostname() == "" || u.User != nil || u.RawQuery != "" || u.Fragment != "" || u.Path != "/v1/config" {
		return errors.New("нужен точный HTTPS URL управления")
	}
	if !idPattern.MatchString(c.AgentID) || !secretPattern.MatchString(c.Credential) || !secretPattern.MatchString(c.TunnelToken) {
		return errors.New("недопустимые учётные данные")
	}
	if c.RelayHost == "" || c.RelayName == "" || c.RelayPort < 1024 || c.RelayPort > 65535 {
		return errors.New("недопустимый relay")
	}
	for _, p := range []string{c.CAFile, c.CertFile, c.KeyFile, c.FRPC} {
		if !filepath.IsAbs(p) {
			return errors.New("нужны абсолютные пути")
		}
	}
	if len(c.Allowed) == 0 || len(c.Allowed) > 128 {
		return errors.New("нужен локальный список разрешённых назначений")
	}
	for _, t := range c.Allowed {
		if !privateTarget(t) {
			return errors.New("недопустимое локальное назначение")
		}
	}
	return nil
}
func (s Snapshot) validate(c Local) error {
	if s.Revision < 1 || s.LeaseSeconds < 1 || s.LeaseSeconds > 30 || len(s.Resources) > 128 {
		return errors.New("недопустимая версия или срок конфигурации")
	}
	ids := map[int]bool{}
	ports := map[int]bool{}
	for _, r := range s.Resources {
		if r.ID < 1 || ids[r.ID] || ports[r.RelayPort] || r.RelayPort < 1024 || r.RelayPort > 65535 || r.RelayPort == c.RelayPort {
			return errors.New("неоднозначный ресурс")
		}
		ids[r.ID] = true
		ports[r.RelayPort] = true
		wanted := Target{r.Address, r.Port}
		found := false
		for _, t := range c.Allowed {
			if t == wanted {
				found = true
			}
		}
		if !privateTarget(wanted) || !found {
			return errors.New("назначение отсутствует в локальном списке")
		}
	}
	return nil
}
func decode(r io.Reader, dst any) error {
	decoder := json.NewDecoder(io.LimitReader(r, 65537))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(dst); err != nil {
		return err
	}
	if err := decoder.Decode(new(any)); err != io.EOF {
		return errors.New("лишние данные JSON")
	}
	return nil
}
func client(c Local) (*http.Client, error) {
	ca, err := os.ReadFile(c.CAFile)
	if err != nil {
		return nil, err
	}
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM(ca) {
		return nil, errors.New("неверный CA")
	}
	cert, err := tls.LoadX509KeyPair(c.CertFile, c.KeyFile)
	if err != nil {
		return nil, err
	}
	return &http.Client{Timeout: 3 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
		Transport: &http.Transport{TLSClientConfig: &tls.Config{MinVersion: tls.VersionTLS13, RootCAs: roots, Certificates: []tls.Certificate{cert}}}}, nil
}
func render(c Local, s Snapshot) ([]byte, error) {
	if err := s.validate(c); err != nil {
		return nil, err
	}
	proxies := make([]any, 0, len(s.Resources))
	for _, r := range s.Resources {
		proxies = append(proxies, map[string]any{"name": resourceName(r.ID), "type": "tcp", "localIP": r.Address, "localPort": r.Port, "remotePort": r.RelayPort})
	}
	return json.Marshal(map[string]any{"serverAddr": c.RelayHost, "serverPort": c.RelayPort, "loginFailExit": false,
		"auth":      map[string]any{"method": "token", "token": c.TunnelToken, "additionalScopes": []string{"HeartBeats", "NewWorkConns"}},
		"transport": map[string]any{"protocol": "tcp", "poolCount": 0, "tls": map[string]any{"enable": true, "certFile": c.CertFile, "keyFile": c.KeyFile, "trustedCaFile": c.CAFile, "serverName": c.RelayName}},
		"log":       map[string]any{"to": "console", "level": "error"}, "proxies": proxies})
}
