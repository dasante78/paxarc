package paxarc

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"regexp"
	"strconv"
)

// TreeMaxDepth is the maximum recursion depth for the virtual directory tree.
const TreeMaxDepth = 12

var treeNodeRe = regexp.MustCompile(`^tree\.(0[1-9]|1[0-2])\.([0-9a-f]{12})$`)

func buildTreePage(decoyPath, name string) (map[string]any, bool) {
	var depth int
	var nodeID string

	if name == "tree" {
		depth = 0
		nodeID = "root"
	} else {
		m := treeNodeRe.FindStringSubmatch(name)
		if m == nil {
			return nil, false
		}
		d, err := strconv.Atoi(m[1])
		if err != nil || d < 1 || d > TreeMaxDepth {
			return nil, false
		}
		depth = d
		nodeID = m[1] + ":" + m[2]
	}

	sum := sha256.Sum256([]byte("paxarc:tree:v1:" + nodeID))
	digest := hex.EncodeToString(sum[:])

	virtualPath := "/git/objects"
	if depth > 0 {
		virtualPath = fmt.Sprintf("/git/objects/%s/%s", digest[:2], digest[2:10])
	}

	entries := []string{
		fmt.Sprintf("pack-%s.idx", digest[10:18]),
		fmt.Sprintf("manifest-%s.json", digest[18:26]),
	}

	links := make(map[string]string, 3)
	if depth < TreeMaxDepth {
		for i := 0; i < 3; i++ {
			childSum := sha256.Sum256([]byte(fmt.Sprintf("paxarc:tree:v1:%s:%d", nodeID, i)))
			child := hex.EncodeToString(childSum[:])[:12]
			links[fmt.Sprintf("%s/%s", child[:2], child[2:10])] = fmt.Sprintf("%s?record=tree.%02d.%s", decoyPath, depth+1, child)
		}
	} else {
		links["root"] = decoyPath + "?record=tree"
	}

	return map[string]any{
		"title":        "Object directory",
		"virtual_path": virtualPath,
		"depth":        depth,
		"max_depth":    TreeMaxDepth,
		"entries":      entries,
		"links":        links,
	}, true
}
