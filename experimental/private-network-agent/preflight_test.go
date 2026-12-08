package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func TestLoadLocalRejectsDirectory(t *testing.T) {
	if _, err := loadLocal(t.TempDir()); err == nil {
		t.Fatal("directory accepted")
	}
}
func TestLoadLocalConfig(t *testing.T) {
	dir := t.TempDir()
	c := local()
	c.ControlURL = "https://panel.example.com:17443/v1/config"
	c.AgentID = "0123456789abcdef0123456789abcdef"
	c.Credential = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
	c.TunnelToken = c.Credential
	c.RelayHost = "panel.example.com"
	c.RelayName = c.RelayHost
	c.CAFile = filepath.Join(dir, "ca.pem")
	c.CertFile = filepath.Join(dir, "agent.pem")
	c.KeyFile = filepath.Join(dir, "agent.key")
	c.FRPC = filepath.Join(dir, "frpc")
	data, _ := json.Marshal(c)
	p := filepath.Join(dir, "agent.json")
	if err := os.WriteFile(p, data, 0600); err != nil {
		t.Fatal(err)
	}
	got, err := loadLocal(p)
	if err != nil || got.AgentID != c.AgentID {
		t.Fatal(err)
	}
	c.ControlURL = "http://panel.example.com/v1/config"
	data, _ = json.Marshal(c)
	os.WriteFile(p, data, 0600)
	if _, err = loadLocal(p); err == nil {
		t.Fatal("HTTP accepted")
	}
}
