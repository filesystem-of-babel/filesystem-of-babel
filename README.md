# Filesytem of Babel

BabelFS is a virtual filesystem inspired by the **Library of Babel**. Instead of storing files on disk, BabelFS generates an enormous deterministic library of directories and files mathematically from a seed.

Every path in the filesystem represents a location in this library. The same seed and the same path will always produce the exact same file contents, allowing anyone to recreate the same library without sharing any actual files.

The filesystem is generated lazily, meaning directories are created only when accessed, and files are generated only when opened or searched. This allows BabelFS to represent a massive virtual universe without requiring large amounts of storage.

---

## Features

- Deterministic virtual filesystem using **FUSE**
- Lazy directory and file generation
- Reproducible universes using a shared seed
- Generated text and PNG files
- SHA256 content addressing
- Brute-force searching through the generated universe
- Bounded caching to keep memory usage controlled
- Read-only filesystem design
- Shareable file discoveries using:
  - Seed
  - Path
  - SHA256 hash

---

# How It Works

A file is not stored anywhere. Instead, BabelFS calculates its contents from its location:

```

seed + path → generated content → SHA256

```

Anyone using the same seed and program can recreate the exact same file.

Example:

Discovering:

```

/yjf/ubj/ws3.txt

```

with the seed:

```

q7m4v9x2c8p1r5t0b6n3s8d4f1h9k2z

````

will always generate the same content on every machine.

---

# Commands

## Mount the BabelFS Filesystem

Mount the virtual filesystem:

```bash
python3 babelfs.py mount ./babel
````

Options:

* `--daemon`

  * Run BabelFS in the background.

* `--allow-other`

  * Allow other users on the system to access the mounted filesystem.

---

## Search the Library

Search generated files for a string:

```bash
python3 babelfs.py search hello
```

Example result:

```
[found] path=/yjf/ubj/ws3.txt
[found] kind=txt
[found] sha256=011ed4b63d7374f0dce598a0382fe9aadfd7156112f17372f46e5d31332f76ce
```

The search process walks through generated files until it discovers the requested text.

### Search Options

#### Limit Results

Limit the number of files searched:

```bash
--limit NUMBER
```

Example:

```bash
python3 babelfs.py search hello --limit 1000
```

---

#### Progress Reporting

Change how often search progress is displayed:

```bash
--progress-every NUMBER
```

Example:

```bash
python3 babelfs.py search hello --progress-every 5000
```

---

#### Ignore Case

Perform a case-insensitive search:

```bash
--ignore-case
```

Example:

```bash
python3 babelfs.py search Hello --ignore-case
```

---

# Find a File by SHA256

Search the universe for a specific file hash:

```bash
python3 babelfs.py sha-search SHA256_HASH
```

Example:

```bash
python3 babelfs.py sha-search 011ed4b63d7374f0dce598a0382fe9aadfd7156112f17372f46e5d31332f76ce
```

If the file exists in the generated tree, BabelFS can locate its path.

---

# Generate a SHA256 Fingerprint

Get the SHA256 hash of a generated file:

```bash
python3 babelfs.py sha256 /path/to/file.txt
```

Example:

```bash
python3 babelfs.py sha256 /yjf/ubj/ws3.txt
```

Output:

```
[sha256] path=/yjf/ubj/ws3.txt
[sha256] sha256=011ed4b63d7374f0dce598a0382fe9aadfd7156112f17372f46e5d31332f76ce
```

---

# Display a Generated File

Print the contents of a generated text file:

```bash
python3 babelfs.py show /path/to/file.txt
```

Example:

```bash
python3 babelfs.py show /yjf/ubj/ws3.txt
```

---

# Sharing Discoveries

A discovered file does not need to be uploaded or transferred.

A location can be shared using:

* The seed
* The file path
* The SHA256 hash

Example:

```
Seed:
q7m4v9x2c8p1r5t0b6n3s8d4f1h9k2z

Path:
/yjf/ubj/ws3.txt

SHA256:
011ed4b63d7374f0dce598a0382fe9aadfd7156112f17372f46e5d31332f76ce
```

Anyone with the same seed and BabelFS can recreate the exact same file.
