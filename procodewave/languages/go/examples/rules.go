// semgrep 규칙 예시: ruleid = 잡아야 함, ok = 잡으면 안 됨
package examples

func tlsConfig(config *tls.Config) {
	// ruleid: generic.tls-verify-disabled
	_ = &tls.Config{InsecureSkipVerify: true}
	// ruleid: generic.tls-verify-disabled
	_ = Options{InsecureSkipVerify: true}
	// ruleid: go.tls-skip-verify-assigned
	config.InsecureSkipVerify = true
	// ruleid: go.tls-skip-verify-assigned
	config.TLS.InsecureSkipVerify = true
	// ok: go.tls-skip-verify-assigned
	config.InsecureSkipVerify = false
	// ok: go.tls-skip-verify-assigned
	_ = "config.InsecureSkipVerify = true"
	// ok: generic.tls-verify-disabled
	_ = &tls.Config{InsecureSkipVerify: false}
	// ok: generic.tls-verify-disabled
	_ = "InsecureSkipVerify: true"
}

func command(input string) {
	// semgrep-only
	// ruleid: generic.os-command
	exec.Command("sh", "-c", input)
	// semgrep-only
	// ruleid: generic.os-command
	exec.Command("bash", "-c", "ping "+input)
	// ok: generic.os-command
	exec.Command("sh", "-c", "uptime")
	// ok: generic.os-command
	exec.Command("ping", input)
}
