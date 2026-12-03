// Command goindex scans a CornMark Go module root and emits a JSON index
// of packages, top-level functions, and package-main entrypoints. It is
// trusted runner tooling baked into the sandbox image — it only parses
// Go source with go/parser and never executes student code.
package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"go/ast"
	"go/parser"
	"go/token"
	"os"
	"path/filepath"
	"sort"
	"strings"
)

type FuncInfo struct {
	Name     string `json:"name"`
	Dir      string `json:"dir"`
	Pkg      string `json:"pkg"`
	Import   string `json:"import"`
	Exported bool   `json:"exported"`
	Generic  bool   `json:"generic"`
}

type PkgInfo struct {
	Dir    string `json:"dir"`
	Name   string `json:"name"`
	Import string `json:"import"`
	Main   bool   `json:"main"`
}

type MainInfo struct {
	Dir    string `json:"dir"`
	File   string `json:"file"`
	Import string `json:"import"`
}

type Index struct {
	Module   string     `json:"module"`
	Packages []PkgInfo  `json:"packages"`
	Funcs    []FuncInfo `json:"funcs"`
	Mains    []MainInfo `json:"mains"`
}

func modulePath(root string) string {
	data, err := os.ReadFile(filepath.Join(root, "go.mod"))
	if err != nil {
		return ""
	}
	for _, line := range strings.Split(string(data), "\n") {
		line = strings.TrimSpace(line)
		if strings.HasPrefix(line, "module ") {
			return strings.TrimSpace(strings.TrimPrefix(line, "module "))
		}
	}
	return ""
}

func skipDir(name string) bool {
	return name == "testdata" || strings.HasPrefix(name, ".") || strings.HasPrefix(name, "_") || name == "vendor"
}

func main() {
	root := flag.String("root", ".", "module root directory")
	flag.Parse()

	module := modulePath(*root)
	if module == "" {
		fmt.Fprintln(os.Stderr, "goindex: no module directive in go.mod")
		os.Exit(2)
	}

	pkgs := map[string]*PkgInfo{}
	funcs := []FuncInfo{}
	mains := map[string]*MainInfo{}
	mainFuncs := map[string]bool{}

	fset := token.NewFileSet()
	err := filepath.WalkDir(*root, func(path string, d os.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if d.IsDir() {
			if path != *root && skipDir(d.Name()) {
				return filepath.SkipDir
			}
			return nil
		}
		if !strings.HasSuffix(d.Name(), ".go") || strings.HasSuffix(d.Name(), "_test.go") {
			return nil
		}
		rel, err := filepath.Rel(*root, path)
		if err != nil {
			return err
		}
		dir := filepath.ToSlash(filepath.Dir(rel))
		if dir == "." {
			dir = ""
		}
		f, err := parser.ParseFile(fset, path, nil, parser.SkipObjectResolution)
		if err != nil {
			// Unparseable files are reported by the compile stage; the
			// index just skips them.
			return nil
		}
		pkgName := f.Name.Name
		imp := module
		if dir != "" {
			imp = module + "/" + dir
		}
		pi, ok := pkgs[dir]
		if !ok {
			pi = &PkgInfo{Dir: dir, Name: pkgName, Import: imp, Main: pkgName == "main"}
			pkgs[dir] = pi
		} else if pi.Name != pkgName {
			// Mixed package names in one dir — go/build rejects this at
			// compile time; record the first and let the compiler report.
		}
		for _, decl := range f.Decls {
			fd, ok := decl.(*ast.FuncDecl)
			if !ok || fd.Recv != nil || fd.Name == nil {
				continue
			}
			generic := fd.Type.TypeParams != nil && len(fd.Type.TypeParams.List) > 0
			funcs = append(funcs, FuncInfo{
				Name:     fd.Name.Name,
				Dir:      dir,
				Pkg:      pkgName,
				Import:   imp,
				Exported: ast.IsExported(fd.Name.Name),
				Generic:  generic,
			})
			if fd.Name.Name == "main" && pkgName == "main" {
				mainFuncs[dir] = true
				mains[dir] = &MainInfo{Dir: dir, File: filepath.ToSlash(rel), Import: imp}
			}
		}
		return nil
	})
	if err != nil {
		fmt.Fprintln(os.Stderr, "goindex:", err)
		os.Exit(2)
	}

	pkgList := make([]PkgInfo, 0, len(pkgs))
	for _, pi := range pkgs {
		pkgList = append(pkgList, *pi)
	}
	sort.Slice(pkgList, func(i, j int) bool { return pkgList[i].Dir < pkgList[j].Dir })
	sort.Slice(funcs, func(i, j int) bool {
		if funcs[i].Dir != funcs[j].Dir {
			return funcs[i].Dir < funcs[j].Dir
		}
		return funcs[i].Name < funcs[j].Name
	})
	mainList := make([]MainInfo, 0, len(mains))
	for _, mi := range mains {
		if mainFuncs[mi.Dir] {
			mainList = append(mainList, *mi)
		}
	}
	sort.Slice(mainList, func(i, j int) bool { return mainList[i].Dir < mainList[j].Dir })

	out := Index{Module: module, Packages: pkgList, Funcs: funcs, Mains: mainList}
	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	if err := enc.Encode(out); err != nil {
		fmt.Fprintln(os.Stderr, "goindex:", err)
		os.Exit(2)
	}
}
