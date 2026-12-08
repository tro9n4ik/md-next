package main

import (
	"context"
	"errors"
	"os"
	"os/exec"
	"runtime"
	"strings"
	"time"
)

const frpVersion = "0.72.0"

func privateFile(path string) error {
	info, err := os.Lstat(path)
	if err != nil || !info.Mode().IsRegular() {
		return errors.New("нужен обычный файл конфигурации или ключа, без symlink")
	}
	if runtime.GOOS != "windows" && info.Mode().Perm()&0077 != 0 {
		return errors.New("конфигурация и ключи должны иметь права 0600")
	}
	return nil
}
func loadLocal(path string) (Local, error) {
	var c Local
	if err := privateFile(path); err != nil {
		return c, err
	}
	f, err := os.Open(path)
	if err != nil {
		return c, errors.New("не удалось открыть конфигурацию")
	}
	defer f.Close()
	if err = decode(f, &c); err != nil {
		return c, errors.New("неверный формат конфигурации")
	}
	return c, c.validate()
}
func preflight(c Local) error {
	if err := c.validate(); err != nil {
		return err
	}
	if err := privateFile(c.KeyFile); err != nil {
		return err
	}
	h, err := client(c)
	if err != nil {
		return errors.New("не удалось загрузить сертификаты и ключ")
	}
	h.CloseIdleConnections()
	info, err := os.Stat(c.FRPC)
	if err != nil || !info.Mode().IsRegular() {
		return errors.New("не найден frpc")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	output, err := exec.CommandContext(ctx, c.FRPC, "-v").Output()
	if err != nil || strings.TrimSpace(string(output)) != frpVersion {
		return errors.New("нужен frpc версии " + frpVersion)
	}
	return nil
}
