import { closeSync, lstatSync, mkdirSync, openSync } from "node:fs";
import { dirname, resolve } from "node:path";

export function privateFile(path) {
  if (typeof path !== "string" || !path || path === ":memory:") {
    throw new TypeError("Supply a database path in a private directory");
  }
  const file = resolve(path);
  const dir = dirname(file);
  mkdirSync(dir, { recursive:true, mode:0o700 });
  const verify = (stat, mask) => {
    if (!process.getuid || stat.uid !== process.getuid() || (stat.mode & mask)) {
      throw new Error("Use an owner-only directory (0700) and database (0600) on a POSIX filesystem");
    }
  };
  const parent = lstatSync(dir);
  if (!parent.isDirectory()) throw new Error("Expected a private directory");
  verify(parent, 0o077);
  try { closeSync(openSync(file, "wx", 0o600)); }
  catch (e) { if (e.code !== "EEXIST") throw e; }
  const stat = lstatSync(file);
  if (!stat.isFile() || stat.nlink !== 1) throw new Error("Expected an ordinary, unlinked database file");
  verify(stat, 0o177);
  return file;
}
