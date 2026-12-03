package obs

import (
	"os"
	"path/filepath"
	"regexp"
	"strings"
)

var secretName = regexp.MustCompile(`^[A-Z][A-Z0-9_]*$`)

// LoadSecretFiles reads secrets mounted as files: every file named like an environment variable in
// a directory under dir (dir/<secret>/<KEY>, as the Helm chart mounts them) sets that variable,
// with one trailing newline removed. A variable already set in the environment is kept. It returns
// how many variables were set; a missing dir is not an error.
func LoadSecretFiles(dir string) (int, error) {
	secrets, err := os.ReadDir(dir)
	if os.IsNotExist(err) {
		return 0, nil
	}
	if err != nil {
		return 0, err
	}
	n := 0
	for _, s := range secrets {
		if strings.HasPrefix(s.Name(), ".") {
			continue
		}
		info, err := os.Stat(filepath.Join(dir, s.Name())) // follows symlinks
		if err != nil {
			return n, err
		}
		if !info.IsDir() {
			continue
		}
		files, err := os.ReadDir(filepath.Join(dir, s.Name()))
		if err != nil {
			return n, err
		}
		for _, f := range files {
			if !secretName.MatchString(f.Name()) {
				continue // Kubernetes' ..data and timestamp entries, or anything else
			}
			if _, set := os.LookupEnv(f.Name()); set {
				continue
			}
			b, err := os.ReadFile(filepath.Join(dir, s.Name(), f.Name()))
			if err != nil {
				return n, err
			}
			if err := os.Setenv(f.Name(), strings.TrimSuffix(string(b), "\n")); err != nil {
				return n, err
			}
			n++
		}
	}
	return n, nil
}
