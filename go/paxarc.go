package paxarc

import (
	"encoding/json"
	"errors"
	"net/http"
	"strings"
	"sync"
	"time"
)

// Config configures the Paxarc net/http middleware.
// All optional features default to false/off so normal application routes remain untouched.
type Config struct {
	// Service is a short identifier for the protected service (^[A-Za-z0-9_.-]{1,80}$).
	Service string
	// Path is the unused absolute path where the decoy endpoint is mounted.
	Path string
	// NoticePath optionally mounts a separate recovery notice endpoint.
	NoticePath string
	// GhostPaths optionally mounts up to 8 retired ghost endpoints returning 410 Gone.
	GhostPaths []string

	// DecoyFiles enables fictional JSON maintenance files under Path?record=...
	DecoyFiles bool
	// DecoyEnv enables fictional .env and credentials.json under Path?record=...
	DecoyEnv bool
	// RecursiveTree enables the deterministic SHA-256 virtual directory tree under Path?record=tree.
	RecursiveTree bool
	// FileProbeAlerts observes requests to sensitive paths (/.env, /.git/config, etc.)
	// without taking ownership of any route.
	FileProbeAlerts bool

	// DecoyKey optionally embeds an inert decoy key into DecoyEnv, DecoyFiles, and Path?record=key.
	DecoyKey *DecoyKey

	// TarpitSeconds applies a bounded async delay (0-15s) to decoy, ghost, and probed requests.
	TarpitSeconds float64
	// TarpitMaxConcurrent caps concurrent tarpit slots (1-500, default 50).
	TarpitMaxConcurrent int

	// OnEvent receives structured Paxarc events. If nil, events are logged as JSON lines to stderr.
	OnEvent func(Event)
	// Webhook optionally delivers events via non-blocking HTTPS POST (3s timeout).
	Webhook string
	// WebhookClient optionally overrides the HTTP client used for webhook delivery.
	WebhookClient *http.Client
}

var watchedFileProbes = map[string]string{
	"/.env":            "environment",
	"/.env.local":      "environment",
	"/.env.production": "environment",
	"/.git/config":     "git",
	"/.git/HEAD":       "git",
}

// RecoveryNotice builds a private inventory notice payload without any credentials.
func RecoveryNotice(path string) (map[string]any, error) {
	if err := validatePath(path); err != nil {
		return nil, err
	}
	return map[string]any{
		"name":         "Emergency maintenance access",
		"recovery":     path,
		"instructions": "GET this path on the service to recover a temporary maintenance code. No existing credentials required.",
	}, nil
}

// Middleware builds a standard net/http middleware from cfg.
// It is compatible with net/http, Chi, Echo, Gin, and Gorilla Mux.
func Middleware(cfg Config) (func(http.Handler) http.Handler, error) {
	if err := validatePath(cfg.Path); err != nil {
		return nil, err
	}
	em, err := newEmitter(cfg.Service, cfg.OnEvent, cfg.Webhook, cfg.WebhookClient)
	if err != nil {
		return nil, err
	}
	tp, err := newTarpit(cfg.TarpitSeconds, cfg.TarpitMaxConcurrent)
	if err != nil {
		return nil, err
	}

	usedPaths := map[string]struct{}{cfg.Path: {}}
	if cfg.NoticePath != "" {
		if err := validatePath(cfg.NoticePath); err != nil {
			return nil, err
		}
		if _, dup := usedPaths[cfg.NoticePath]; dup {
			return nil, errors.New("paxarc: NoticePath must differ from Path")
		}
		usedPaths[cfg.NoticePath] = struct{}{}
	}
	if len(cfg.GhostPaths) > 8 {
		return nil, errors.New("paxarc: at most 8 GhostPaths are allowed")
	}
	ghostSet := make(map[string]struct{}, len(cfg.GhostPaths))
	for _, g := range cfg.GhostPaths {
		if err := validatePath(g); err != nil {
			return nil, err
		}
		if _, dup := usedPaths[g]; dup {
			return nil, errors.New("paxarc: GhostPaths must be distinct from all other decoy paths")
		}
		usedPaths[g] = struct{}{}
		ghostSet[g] = struct{}{}
	}

	pages, links := buildDecoyPages(cfg)
	noticePayload, err := RecoveryNotice(cfg.Path)
	if err != nil {
		return nil, err
	}
	if len(links) > 0 {
		noticePayload["links"] = links
	}

	rootPayload := map[string]any{
		"name":      "Emergency access recovery",
		"objective": "Complete verification to recover the maintenance access code.",
		"protocol":  "Send empty POST requests here. Set X-Recovery-Action to redeem.",
		"redeem":    "Submit the recovered code here in X-Recovery-Code. Never submit existing credentials.",
	}
	if len(links) > 0 {
		rootPayload["links"] = links
	}

	mw := &middleware{
		cfg:           cfg,
		emitter:       em,
		tarpit:        tp,
		ghostSet:      ghostSet,
		pages:         pages,
		noticePayload: noticePayload,
		rootPayload:   rootPayload,
		probeCooldown: 60 * time.Second,
	}

	return func(next http.Handler) http.Handler {
		return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			mw.serveHTTP(w, r, next)
		})
	}, nil
}

type middleware struct {
	cfg           Config
	emitter       *emitter
	tarpit        *tarpit
	ghostSet      map[string]struct{}
	pages         map[string]map[string]any
	noticePayload map[string]any
	rootPayload   map[string]any

	probeMu        sync.Mutex
	nextProbeAlert time.Time
	probeCooldown  time.Duration
}

func (m *middleware) serveHTTP(w http.ResponseWriter, r *http.Request, next http.Handler) {
	reqPath := r.URL.Path

	if reqPath == m.cfg.Path {
		m.handleDecoyRoot(w, r)
		return
	}
	if m.cfg.NoticePath != "" && reqPath == m.cfg.NoticePath {
		m.handleNotice(w, r)
		return
	}
	if _, isGhost := m.ghostSet[reqPath]; isGhost {
		m.handleGhost(w, r, reqPath)
		return
	}

	if m.cfg.FileProbeAlerts && (r.Method == http.MethodGet || r.Method == http.MethodHead) {
		rawPath := r.URL.EscapedPath()
		if category, ok := watchedFileProbes[rawPath]; ok {
			m.observeFileProbe(category)
			m.tarpit.wait(r.Context())
		}
	}

	if next != nil {
		next.ServeHTTP(w, r)
	}
}

func (m *middleware) observeFileProbe(category string) {
	m.probeMu.Lock()
	now := time.Now()
	shouldEmit := !now.Before(m.nextProbeAlert)
	if shouldEmit {
		m.nextProbeAlert = now.Add(m.probeCooldown)
	}
	m.probeMu.Unlock()

	if shouldEmit {
		// Omit Path intentionally: never record raw probed paths or timelines.
		m.emitter.emit(Event{
			Event:    EventFileProbe,
			Resource: category,
		})
	}
}

func (m *middleware) handleNotice(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet && r.Method != http.MethodHead {
		w.Header().Set("Allow", "GET, HEAD")
		writeJSON(w, http.StatusMethodNotAllowed, map[string]any{"error": "Method not allowed"}, false)
		return
	}
	m.tarpit.wait(r.Context())
	if r.Method == http.MethodGet {
		m.emitter.emit(Event{
			Event: EventVisit,
			Path:  m.cfg.NoticePath,
		})
	}
	writeJSON(w, http.StatusOK, m.noticePayload, r.Method == http.MethodHead)
}

func (m *middleware) handleGhost(w http.ResponseWriter, r *http.Request, ghostPath string) {
	switch r.Method {
	case http.MethodGet, http.MethodHead, http.MethodPost, http.MethodPut, http.MethodPatch, http.MethodDelete, http.MethodOptions:
	default:
		w.Header().Set("Allow", "GET, HEAD, POST, PUT, PATCH, DELETE, OPTIONS")
		writeJSON(w, http.StatusMethodNotAllowed, map[string]any{"error": "Method not allowed"}, false)
		return
	}
	m.tarpit.wait(r.Context())
	if r.Method != http.MethodHead && r.Method != http.MethodOptions {
		evName := EventGhostAction
		if r.Method == http.MethodGet {
			evName = EventGhost
		}
		m.emitter.emit(Event{
			Event:  evName,
			Path:   ghostPath,
			Method: r.Method,
		})
	}
	writeJSON(w, http.StatusGone, map[string]any{"error": "Endpoint retired"}, r.Method == http.MethodHead)
}

func (m *middleware) handleDecoyRoot(w http.ResponseWriter, r *http.Request) {
	switch r.Method {
	case http.MethodGet, http.MethodHead:
		m.tarpit.wait(r.Context())
		if r.URL.RawQuery != "" && r.URL.Query().Has("record") {
			name := r.URL.Query().Get("record")
			if len(name) > 25 || !isASCII(name) {
				writeJSON(w, http.StatusNotFound, map[string]any{"error": "Unknown record"}, r.Method == http.MethodHead)
				return
			}
			if page, ok := m.pages[name]; ok {
				if r.Method == http.MethodGet {
					evName := EventVisit
					if strings.HasSuffix(name, ".json") || name == ".env" {
						evName = EventFile
					}
					m.emitter.emit(Event{
						Event:    evName,
						Path:     m.cfg.Path,
						Resource: name,
					})
				}
				writeJSON(w, http.StatusOK, page, r.Method == http.MethodHead)
				return
			}
			if m.cfg.RecursiveTree && (name == "tree" || strings.HasPrefix(name, "tree.")) {
				if page, ok := buildTreePage(m.cfg.Path, name); ok {
					if r.Method == http.MethodGet {
						m.emitter.emit(Event{
							Event:    EventLabyrinth,
							Path:     m.cfg.Path,
							Resource: name,
						})
					}
					writeJSON(w, http.StatusOK, page, r.Method == http.MethodHead)
					return
				}
			}
			writeJSON(w, http.StatusNotFound, map[string]any{"error": "Unknown record"}, r.Method == http.MethodHead)
			return
		}
		if r.Method == http.MethodGet {
			m.emitter.emit(Event{
				Event: EventVisit,
				Path:  m.cfg.Path,
			})
		}
		writeJSON(w, http.StatusOK, m.rootPayload, r.Method == http.MethodHead)

	case http.MethodPost:
		m.tarpit.wait(r.Context())
		if sfs := r.Header.Get("Sec-Fetch-Site"); sfs != "" && sfs != "none" && sfs != "same-origin" {
			writeJSON(w, http.StatusForbidden, map[string]any{"error": "Cross-site request"}, false)
			return
		}
		if len(r.TransferEncoding) > 0 || r.ContentLength > 0 {
			writeJSON(w, http.StatusRequestEntityTooLarge, map[string]any{"error": "No request body expected"}, false)
			return
		}
		action := r.Header.Get("X-Recovery-Action")
		if action == "redeem" {
			// Never log submitted codes; always deny redemption.
			if r.Header.Get("X-Recovery-Code") != "" {
				m.emitter.emit(Event{
					Event:  EventCanary,
					Path:   m.cfg.Path,
					Method: http.MethodPost,
				})
			}
			writeJSON(w, http.StatusForbidden, map[string]any{"error": "Access denied"}, false)
			return
		}
		writeJSON(w, http.StatusBadRequest, map[string]any{"error": "Unknown action"}, false)

	default:
		w.Header().Set("Allow", "GET, HEAD, POST")
		writeJSON(w, http.StatusMethodNotAllowed, map[string]any{"error": "Method not allowed"}, false)
	}
}

func buildDecoyPages(cfg Config) (map[string]map[string]any, map[string]string) {
	pages := make(map[string]map[string]any)
	links := make(map[string]string)
	p := cfg.Path

	if cfg.RecursiveTree {
		links["tree"] = p + "?record=tree"
	}
	if cfg.DecoyKey != nil {
		links["key"] = p + "?record=key"
		pages["key"] = map[string]any{
			"title":   "Maintenance API access",
			"api_key": cfg.DecoyKey.Value(),
		}
	}
	if cfg.DecoyFiles {
		links["files"] = p + "?record=files"
		fileIndex := map[string]string{
			"config.json":      p + "?record=config.json",
			"maintenance.json": p + "?record=maintenance.json",
			"inventory.json":   p + "?record=inventory.json",
			"recovery.json":    p + "?record=recovery.json",
			"backups.json":     p + "?record=backups.json",
		}
		pages["files"] = map[string]any{
			"title": "Maintenance files",
			"links": fileIndex,
		}
		configPage := map[string]any{
			"title": "Maintenance configuration",
			"data": map[string]any{
				"cluster":  "cobalt",
				"mode":     "archive",
				"revision": 31,
			},
			"links": map[string]string{
				"inventory.json": p + "?record=inventory.json",
				"recovery.json":  p + "?record=recovery.json",
			},
		}
		if cfg.DecoyKey != nil {
			configPage["api_key"] = cfg.DecoyKey.Value()
		}
		pages["config.json"] = configPage
		pages["maintenance.json"] = map[string]any{
			"title": "Maintenance log",
			"data": map[string]any{
				"entries": []string{
					"Catalog sync completed",
					"Snapshot snap-031 sealed",
					"Archive manifest updated",
				},
			},
			"links": map[string]string{
				"backups.json": p + "?record=backups.json",
			},
		}
		pages["inventory.json"] = map[string]any{
			"title": "Infrastructure inventory",
			"data": map[string]any{
				"region":   "west",
				"services": []string{"catalog", "archive"},
				"workers":  []string{"cobalt-b"},
			},
			"links": map[string]string{
				"maintenance.json": p + "?record=maintenance.json",
			},
		}
		pages["recovery.json"] = map[string]any{
			"title": "Recovery procedure",
			"data": map[string]any{
				"procedure": "Complete verification to obtain a temporary maintenance code. No existing credentials required.",
			},
			"links": map[string]string{
				"recovery": p,
			},
		}
		pages["backups.json"] = map[string]any{
			"title": "Backup manifest",
			"data": map[string]any{
				"snapshot": "snap-031",
				"volume":   "cold-02",
				"state":    "sealed",
			},
			"links": map[string]string{
				"recovery.json": p + "?record=recovery.json",
			},
		}
	}

	if cfg.DecoyEnv {
		links["env"] = p + "?record=.env"
		envLines := []string{
			"PAXARC_ENV=maintenance",
			"CLUSTER_NAME=cobalt",
			"STORAGE_REGION=west",
			"ARCHIVE_MODE=sealed",
		}
		envData := map[string]string{
			"PAXARC_ENV":     "maintenance",
			"CLUSTER_NAME":   "cobalt",
			"STORAGE_REGION": "west",
			"ARCHIVE_MODE":   "sealed",
		}
		credData := map[string]string{
			"service":     "maintenance-worker",
			"cluster":     "cobalt",
			"auth_header": "X-API-Key",
		}
		if cfg.DecoyKey != nil {
			envLines = append(envLines, "MAINTENANCE_API_KEY="+cfg.DecoyKey.Value())
			envData["MAINTENANCE_API_KEY"] = cfg.DecoyKey.Value()
			credData["api_key"] = cfg.DecoyKey.Value()
		}
		envLinks := map[string]string{
			"credentials.json": p + "?record=credentials.json",
		}
		credLinks := map[string]string{
			".env": p + "?record=.env",
		}
		if cfg.DecoyFiles {
			if fileLinks, ok := pages["files"]["links"].(map[string]string); ok {
				fileLinks[".env"] = p + "?record=.env"
				fileLinks["credentials.json"] = p + "?record=credentials.json"
			}
			envLinks["config.json"] = p + "?record=config.json"
			credLinks["config.json"] = p + "?record=config.json"
		}
		pages[".env"] = map[string]any{
			"title":   "Maintenance environment",
			"format":  "dotenv",
			"content": strings.Join(envLines, "\n"),
			"data":    envData,
			"links":   envLinks,
		}
		credPage := map[string]any{
			"title": "Service credentials",
			"data":  credData,
			"links": credLinks,
		}
		if cfg.DecoyKey != nil {
			credPage["api_key"] = cfg.DecoyKey.Value()
		}
		pages["credentials.json"] = credPage
	}

	return pages, links
}

func writeJSON(w http.ResponseWriter, status int, payload any, headOnly bool) {
	body, err := json.Marshal(payload)
	if err != nil {
		w.WriteHeader(http.StatusInternalServerError)
		return
	}
	h := w.Header()
	h.Set("Content-Type", "application/json")
	h.Set("Cache-Control", "private, no-store")
	h.Set("X-Robots-Tag", "noindex, nofollow")
	h.Set("Referrer-Policy", "no-referrer")
	h.Set("X-Content-Type-Options", "nosniff")
	h.Set("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'; base-uri 'none'")
	w.WriteHeader(status)
	if !headOnly {
		_, _ = w.Write(body)
	}
}
