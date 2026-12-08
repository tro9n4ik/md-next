package main

import (
	"bytes"
	"encoding/json"
	"strings"
	"testing"
)

func local() Local { return Local{Allowed: []Target{{"192.168.1.2", 8123}}, RelayPort: 17000} }
func snapshot() Snapshot {
	return Snapshot{Revision: 1, LeaseSeconds: 20, Resources: []Resource{{1, "192.168.1.2", 8123, 18000}}}
}

func TestNewDeviceNeedsLocalApproval(t *testing.T) {
	c := local()
	s := snapshot()
	s.Resources = append(s.Resources, Resource{2, "192.168.1.50", 80, 18001})
	filtered, err := s.approved(c)
	if err != nil || len(filtered.Resources) != 1 || len(filtered.Pending) != 1 {
		t.Fatalf("proposal: %+v %v", filtered, err)
	}
	data, err := render(c, filtered)
	if err != nil || bytes.Contains(data, []byte("192.168.1.50")) {
		t.Fatal("unapproved target entered tunnel")
	}
	c.Allowed = append(c.Allowed, Target{"192.168.1.50", 80})
	filtered, err = s.approved(c)
	if err != nil || len(filtered.Resources) != 2 || len(filtered.Pending) != 0 {
		t.Fatal("approval not applied")
	}
	s.Resources[1].Address = "127.0.0.1"
	if _, err = s.approved(c); err == nil {
		t.Fatal("unsafe remote proposal accepted")
	}
}
func TestStrictDestination(t *testing.T) {
	for _, address := range []string{"localhost", "127.0.0.1", "169.254.169.254", "8.8.8.8", "::1", "fe80::1", "::ffff:192.168.1.2", "192.168.1.255"} {
		if privateTarget(Target{address, 80}) {
			t.Fatal(address)
		}
	}
	c := local()
	s := snapshot()
	if err := s.validate(c); err != nil {
		t.Fatal(err)
	}
	s.Resources[0].Address = "192.168.1.3"
	if s.validate(c) == nil {
		t.Fatal("arbitrary LAN destination accepted")
	}
}
func TestLeaseAndDuplicates(t *testing.T) {
	for _, lease := range []int{-1, 0, 31} {
		s := snapshot()
		s.LeaseSeconds = lease
		if s.validate(local()) == nil {
			t.Fatal(lease)
		}
	}
	s := snapshot()
	s.Resources = append(s.Resources, s.Resources[0])
	if s.validate(local()) == nil {
		t.Fatal("duplicate accepted")
	}
}
func TestRenderOnlyTCPAndTLS(t *testing.T) {
	c := local()
	c.TunnelToken = "secret"
	c.RelayName = "relay.example.com"
	blob, err := render(c, snapshot())
	if err != nil {
		t.Fatal(err)
	}
	var output map[string]any
	if err = json.Unmarshal(blob, &output); err != nil {
		t.Fatal(err)
	}
	if output["transport"].(map[string]any)["tls"].(map[string]any)["enable"] != true {
		t.Fatal("TLS disabled")
	}
	proxy := output["proxies"].([]any)[0].(map[string]any)
	if proxy["type"] != "tcp" || proxy["localIP"] != "192.168.1.2" || proxy["plugin"] != nil {
		t.Fatal(proxy)
	}
}
func TestRejectUnknownOrTrailingJSON(t *testing.T) {
	for _, text := range []string{`{"revision":1,"command":"execute"}`, `{} {}`, `{} invalid`} {
		if decode(strings.NewReader(text), new(Snapshot)) == nil {
			t.Fatal(text)
		}
	}
}
