package main

import (
	"os"
	"path/filepath"
	"testing"
)

func TestTunnelDirectoryFallback(t *testing.T) {
	state := t.TempDir()
	missing := filepath.Join(state, "missing")
	for _, k := range []string{"TMPDIR", "TEMP", "TMP"} {
		t.Setenv(k, missing)
	}
	dir, err := tunnelDirectory(state)
	if err != nil {
		t.Fatal(err)
	}
	if filepath.Dir(dir) != state {
		t.Fatal("unexpected fallback location")
	}
	if _, err = os.Stat(missing); !os.IsNotExist(err) {
		t.Fatal("created missing system path")
	}
	if _, err = tunnelDirectory(missing); err == nil {
		t.Fatal("expected storage failure")
	}
}
