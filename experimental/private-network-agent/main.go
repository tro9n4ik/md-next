package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"log"
	"net/http"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"strings"
	"syscall"
	"time"
)

const version = "0.4.0"

func resourceName(id int) string { return fmt.Sprintf("resource-%d", id) }

type result struct {
	snapshot Snapshot
	err      error
	denied   bool
}
type process struct {
	cmd  *exec.Cmd
	done chan error
}

func (p *process) stop() {
	if p.cmd == nil {
		return
	}
	_ = p.cmd.Process.Kill()
	<-p.done
	p.cmd = nil
}
func (p *process) start(c Local, path string) error {
	cmd := exec.Command(c.FRPC, "-c", path)
	// Credentials/config never enter command-line arguments, logs, or inherited proxy URLs.
	for _, e := range os.Environ() {
		key, _, _ := strings.Cut(e, "=")
		key = strings.ToUpper(key)
		if key != "HTTP_PROXY" && key != "HTTPS_PROXY" && key != "ALL_PROXY" {
			cmd.Env = append(cmd.Env, e)
		}
	}
	if err := cmd.Start(); err != nil {
		return err
	}
	p.cmd = cmd
	p.done = make(chan error, 1)
	go func() { p.done <- cmd.Wait() }()
	return nil
}
func fetch(ctx context.Context, h *http.Client, c Local) result {
	started := time.Now()
	req, err := http.NewRequestWithContext(ctx, "GET", c.ControlURL, nil)
	if err != nil {
		return result{err: err}
	}
	req.Header.Set("Authorization", "Bearer "+c.Credential)
	req.Header.Set("X-MD-Agent", c.AgentID)
	req.Header.Set("X-MD-Version", version)
	approved, _ := json.Marshal(c.Allowed)
	req.Header.Set("X-MD-Targets", string(approved))
	response, err := h.Do(req)
	if err != nil {
		return result{err: errors.New("сервер управления недоступен")}
	}
	defer response.Body.Close()
	if response.StatusCode != 200 {
		return result{err: errors.New("конфигурация не получена"), denied: response.StatusCode == 401 || response.StatusCode == 403 || response.StatusCode == 410}
	}
	var s Snapshot
	if err = decode(response.Body, &s); err == nil {
		s, err = s.approved(c)
	}
	// Не увеличиваем срок разрешения на время выполнения запроса.
	s.LeaseSeconds -= int(time.Since(started).Seconds()) + 1
	if s.LeaseSeconds < 1 {
		err = errors.New("истёк срок ответа")
	}
	return result{snapshot: s, err: err}
}
func tunnelDirectory(stateDir string) (string, error) {
	dir, err := os.MkdirTemp("", "md-next-private-")
	if err != nil && stateDir != "" {
		return os.MkdirTemp(stateDir, "md-next-private-")
	}
	return dir, err
}

func run(ctx context.Context, c Local) error {
	return runObserved(ctx, c, "", func(string, string, int) {})
}
func runObserved(ctx context.Context, c Local, stateDir string, report func(string, string, int), observe ...func(Snapshot)) error {
	if err := c.validate(); err != nil {
		return err
	}
	h, err := client(c)
	if err != nil {
		return err
	}
	defer h.CloseIdleConnections()
	directory, err := tunnelDirectory(stateDir)
	if err != nil {
		return err
	}
	defer os.RemoveAll(directory)
	if err = os.Chmod(directory, 0700); err != nil {
		return err
	}
	path := filepath.Join(directory, "frpc.json")
	var child process
	defer child.stop()
	var current []byte
	revision := 0
	var expiry <-chan time.Time
	timer := time.NewTimer(time.Hour)
	defer timer.Stop()
	ticker := time.NewTicker(5 * time.Second)
	defer ticker.Stop()
	responses := make(chan result, 1)
	pending := false
	poll := func() {
		if !pending {
			pending = true
			go func() { responses <- fetch(ctx, h, c) }()
		}
	}
	poll()
	for {
		select {
		case <-ctx.Done():
			return nil
		case <-ticker.C:
			// A crashed frpc is restarted only after a fresh authorized configuration.
			poll()
		case <-expiry:
			child.stop()
			current = nil
			expiry = nil
			log.Print("Срок разрешения истёк; туннель остановлен")
			report("offline", "Срок разрешения истёк", 0)
		case r := <-responses:
			pending = false
			if r.err != nil {
				if r.denied {
					child.stop()
					current = nil
					expiry = nil
					timer.Stop()
				}
				log.Print("Не удалось обновить разрешение")
				report("offline", "Нет связи с основным сервером или разрешение отклонено", 0)
				continue
			}
			if r.snapshot.Revision < revision {
				child.stop()
				current = nil
				expiry = nil
				timer.Stop()
				continue
			}
			data, e := render(c, r.snapshot)
			if e != nil {
				return errors.New("неверная конфигурация ресурсов")
			}
			for _, fn := range observe {
				fn(r.snapshot)
			}
			if r.snapshot.Revision == revision && current != nil && !bytes.Equal(data, current) {
				child.stop()
				return errors.New("конфигурация изменена без новой версии")
			}
			if child.cmd != nil {
				select {
				case <-child.done:
					child.cmd = nil
				default:
				}
			}
			if !bytes.Equal(data, current) || child.cmd == nil {
				child.stop()
				if e = os.WriteFile(path, data, 0600); e != nil {
					return e
				}
				if len(r.snapshot.Resources) > 0 {
					if e = child.start(c, path); e != nil {
						return errors.New("не удалось запустить frpc")
					}
				}
				current = data
				revision = r.snapshot.Revision
			}
			if !timer.Stop() {
				select {
				case <-timer.C:
				default:
				}
			}
			timer.Reset(time.Duration(r.snapshot.LeaseSeconds) * time.Second)
			expiry = timer.C
			report("online", "Подключён к основному серверу", len(r.snapshot.Resources))
		}
	}
}
func main() {
	prepare := flag.Bool("prepare-storage", false, "Подготовить только каталоги данных контейнера и завершить работу")
	path := flag.String("config", "", "Локальная конфигурация агента (секретный файл)")
	showVersion := flag.Bool("version", false, "Версия агента")
	check := flag.Bool("check", false, "Проверить конфигурацию без запуска туннеля")
	online := flag.Bool("check-online", false, "Проверить подключение к основному серверу без запуска туннеля")
	web := flag.String("web-listen", "", "Адрес локального веб-интерфейса")
	state := flag.String("state", "/var/lib/md-next-agent", "Каталог настроек веб-интерфейса")
	flag.Parse()
	if *prepare {
		if err := prepareStorage("/bootstrap", "/etc/md-next-private", "/var/lib/md-next-agent"); err != nil {
			log.Fatal("Не удалось подготовить каталоги агента: ", err)
		}
		return
	}
	if *showVersion {
		fmt.Println(version)
		return
	}
	if *web != "" {
		ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
		defer cancel()
		if err := serveWeb(ctx, *web, *path, *state); err != nil {
			log.Fatal(err)
		}
		return
	}
	if !*check && !*online {
		ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
		defer cancel()
		manager, err := newManager(ctx, *path, *state)
		if err != nil {
			log.Fatal(err)
		}
		if manager.active == nil {
			log.Fatal("Не найден конфиг агента. Импортируйте персональный комплект")
		}
		go manager.renewLoop()
		<-ctx.Done()
		manager.close()
		return
	}
	c, err := loadLocal(*path)
	if err != nil {
		log.Fatal(err)
	}
	if *check || *online {
		if err = preflight(c); err != nil {
			log.Fatal(err)
		}
		if *online {
			h, e := client(c)
			if e != nil {
				log.Fatal("Ошибка TLS")
			}
			defer h.CloseIdleConnections()
			r := fetch(context.Background(), h, c)
			if r.err != nil {
				log.Fatal("Основной сервер не выдал разрешённую конфигурацию")
			}
			if _, e = render(c, r.snapshot); e != nil {
				log.Fatal("Недопустимые ресурсы")
			}
			fmt.Println("Связь с основным сервером проверена; туннель не запускался")
		} else {
			fmt.Println("Конфигурация проверена; туннель не запускался")
		}
		return
	}
	if err = preflight(c); err != nil {
		log.Fatal(err)
	}
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	if err = run(ctx, c); err != nil {
		log.Fatal(err)
	}
}
