package main

import (
	"os"
	"path/filepath"
	"runtime"
	"testing"
)

func TestStoragePreparationRejectsForeignMountBeforeMutating(t *testing.T) {
	if runtime.GOOS != "linux" || os.Geteuid() != 0 {
		t.Skip("disposable root runner")
	}
	project := t.TempDir()
	config := filepath.Join(project, "config")
	management := filepath.Join(project, "management")
	for _, path := range []string{config, management} {
		if err := os.Mkdir(path, 0755); err != nil {
			t.Fatal(err)
		}
	}
	foreign := t.TempDir()
	before, _ := os.Stat(config)
	if prepareStorage(project, config, foreign) == nil {
		t.Fatal("foreign mount accepted")
	}
	after, _ := os.Stat(config)
	if before.Mode() != after.Mode() {
		t.Fatal("rejected preparation changed directory")
	}
	if err := os.Symlink(foreign, filepath.Join(project, "wrong")); err != nil {
		t.Fatal(err)
	}
	os.Remove(management)
	if err := os.Symlink(foreign, management); err != nil {
		t.Fatal(err)
	}
	if prepareStorage(project, config, management) == nil {
		t.Fatal("symlink accepted")
	}
	os.Remove(management)
	os.Mkdir(management, 0755)
	keep := filepath.Join(management, "keep")
	os.WriteFile(keep, []byte("preserve"), 0600)
	for i := 0; i < 2; i++ {
		if err := prepareStorage(project, config, management); err != nil {
			t.Fatal(err)
		}
	}
	for _, path := range []string{config, management} {
		info, _ := os.Stat(path)
		if info.Mode().Perm() != 0700 {
			t.Fatal("unsafe mode")
		}
	}
	value, _ := os.ReadFile(keep)
	if string(value) != "preserve" {
		t.Fatal("preparation changed file")
	}
}
