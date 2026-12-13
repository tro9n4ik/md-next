package main

import (
	"errors"
	"os"
	"path/filepath"
)

// Used only by the network-isolated, one-shot init service. It never reads
// configuration files, starts listeners, or recursively changes user data.
func prepareStorage(project, config, management string) error {
	if os.Geteuid() != 0 {
		return errors.New("нужен одноразовый сервис подготовки")
	}
	for name, target := range map[string]string{"config": config, "management": management} {
		source, err := os.Lstat(filepath.Join(project, name))
		if err != nil || !source.IsDir() || source.Mode()&os.ModeSymlink != 0 {
			return errors.New("нужны обычные каталоги config и management")
		}
		mounted, err := os.Lstat(target)
		if err != nil || !mounted.IsDir() || mounted.Mode()&os.ModeSymlink != 0 || !os.SameFile(source, mounted) {
			return errors.New("неверное подключение каталогов данных")
		}
	}
	for _, target := range []string{config, management} {
		if err := os.Chown(target, 65532, 65532); err != nil {
			return errors.New("не удалось назначить владельца каталога")
		}
		if err := os.Chmod(target, 0700); err != nil {
			return errors.New("не удалось ограничить права каталога")
		}
	}
	return nil
}
