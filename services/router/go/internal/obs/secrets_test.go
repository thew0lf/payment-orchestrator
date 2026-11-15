package obs

import (
	"os"
	"path/filepath"
	"testing"
)

func TestLoadSecretFiles(t *testing.T) {
	dir := t.TempDir()
	if err := os.MkdirAll(filepath.Join(dir, "svc-config", "..2026_11_15"), 0o700); err != nil {
		t.Fatal(err)
	}
	// The layout Kubernetes writes: KEY -> ..data/KEY, ..data -> ..<timestamp>.
	if err := os.Symlink("..2026_11_15", filepath.Join(dir, "svc-config", "..data")); err != nil {
		t.Fatal(err)
	}
	write := func(name, body string) {
		if err := os.WriteFile(filepath.Join(dir, "svc-config", "..2026_11_15", name), []byte(body), 0o400); err != nil {
			t.Fatal(err)
		}
		if err := os.Symlink(filepath.Join("..data", name), filepath.Join(dir, "svc-config", name)); err != nil {
			t.Fatal(err)
		}
	}
	if err := os.MkdirAll(filepath.Join(dir, ".hidden"), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, ".hidden", "PAYORCH_TEST_HIDDEN"), []byte("x"), 0o400); err != nil {
		t.Fatal(err)
	}
	write("PAYORCH_TEST_FROM_FILE", "s3cret\n")
	write("PAYORCH_TEST_ALREADY_SET", "from-file")
	write("lowercase", "ignored")
	t.Setenv("PAYORCH_TEST_ALREADY_SET", "from-env")
	t.Setenv("PAYORCH_TEST_FROM_FILE", "")
	os.Unsetenv("PAYORCH_TEST_FROM_FILE")

	n, err := LoadSecretFiles(dir)
	if err != nil || n != 1 {
		t.Fatalf("loaded %d: %v", n, err)
	}
	if got := os.Getenv("PAYORCH_TEST_FROM_FILE"); got != "s3cret" {
		t.Errorf("from file: %q", got)
	}
	if _, set := os.LookupEnv("PAYORCH_TEST_HIDDEN"); set {
		t.Error("dot directories must be skipped")
	}
	if got := os.Getenv("PAYORCH_TEST_ALREADY_SET"); got != "from-env" {
		t.Errorf("the environment must win: %q", got)
	}
	if n, err := LoadSecretFiles(filepath.Join(dir, "missing")); n != 0 || err != nil {
		t.Errorf("missing dir: %d %v", n, err)
	}
}
