import Cocoa
import CryptoKit
import Darwin
import Foundation

// MARK: - Config & Persistence

struct BridgeConfig: Codable {
    var serverURL: String
    var token: String
    var secret: String
    var rootDir: String
    var userName: String
    var browserVisible: Bool?
}

let CONFIG_DIR = FileManager.default.homeDirectoryForCurrentUser
    .appendingPathComponent(".config/mia-bridge", isDirectory: true)
let CONFIG_FILE = CONFIG_DIR.appendingPathComponent("config.json")
let CHECKPOINTS_ROOT = CONFIG_DIR.appendingPathComponent("checkpoints", isDirectory: true)
let LAUNCH_AGENT_PLIST = FileManager.default.homeDirectoryForCurrentUser
    .appendingPathComponent("Library/LaunchAgents/local.mia.bridge.plist")
let DEFAULT_ROOT = FileManager.default.homeDirectoryForCurrentUser
    .appendingPathComponent("Documents/Mia-Bridge", isDirectory: true)
let APP_VERSION = "2.1.0"
let MAX_FILE_BYTES = 512_000
let MAX_AUTO_CHECKPOINTS = 10
let MAX_MANUAL_CHECKPOINTS = 20

let LAN_CANDIDATES = [
    "http://mia.local:3000",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:3000",
]

let FORBIDDEN_NAMES: Set<String> = [
    ".env", ".env.local", ".env.production", ".env.development",
    "id_rsa", "id_ed25519", "id_ecdsa", ".npmrc", ".pypirc", ".netrc",
]
let FORBIDDEN_SUFFIXES: Set<String> = [".pem", ".key", ".p12", ".pfx", ".kdbx"]
let SKIP_DIRS: Set<String> = [".git", "node_modules", ".venv", "venv", "__pycache__", ".next", "dist", "build", ".mia-bridge"]

func loadConfig() -> BridgeConfig? {
    guard let data = try? Data(contentsOf: CONFIG_FILE) else { return nil }
    return try? JSONDecoder().decode(BridgeConfig.self, from: data)
}

func saveConfig(_ cfg: BridgeConfig) throws {
    try FileManager.default.createDirectory(at: CONFIG_DIR, withIntermediateDirectories: true)
    try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: CONFIG_DIR.path)
    let data = try JSONEncoder().encode(cfg)
    try data.write(to: CONFIG_FILE, options: .atomic)
    try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: CONFIG_FILE.path)
}

func deleteConfig() {
    try? FileManager.default.removeItem(at: CONFIG_DIR)
}

// MARK: - Crypto & Signed HTTP

func sha256Hex(_ data: Data) -> String {
    SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
}

func hmacSign(secret: String, ts: String, method: String, path: String, body: Data) -> String {
    let bodyHash = sha256Hex(body)
    let msg = "\(ts)\n\(method.uppercased())\n\(path)\n\(bodyHash)"
    let key = SymmetricKey(data: Data(secret.utf8))
    let mac = HMAC<SHA256>.authenticationCode(for: Data(msg.utf8), using: key)
    return mac.map { String(format: "%02x", $0) }.joined()
}

func signedRequest(cfg: BridgeConfig, method: String, path: String, body: Data = Data(), timeout: TimeInterval = 15) -> (Int, Data, Error?) {
    guard let url = URL(string: cfg.serverURL.trimmingCharacters(in: CharacterSet(charactersIn: "/")) + path) else {
        return (0, Data(), NSError(domain: "MiaBridge", code: 1, userInfo: [NSLocalizedDescriptionKey: "URL serveur invalide"]))
    }
    var req = URLRequest(url: url, timeoutInterval: timeout)
    req.httpMethod = method
    req.setValue("1", forHTTPHeaderField: "X-Mia")
    req.setValue("Bearer \(cfg.token)", forHTTPHeaderField: "Authorization")
    let ts = String(format: "%.3f", Date().timeIntervalSince1970)
    let sig = hmacSign(secret: cfg.secret, ts: ts, method: method, path: path, body: body)
    req.setValue(ts, forHTTPHeaderField: "X-Mia-Bridge-Ts")
    req.setValue(sig, forHTTPHeaderField: "X-Mia-Bridge-Sig")
    if !body.isEmpty {
        req.httpBody = body
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
    }
    let sem = DispatchSemaphore(value: 0)
    var status = 0
    var outData = Data()
    var outErr: Error?
    URLSession.shared.dataTask(with: req) { data, resp, err in
        if let http = resp as? HTTPURLResponse { status = http.statusCode }
        if let d = data { outData = d }
        outErr = err
        sem.signal()
    }.resume()
    sem.wait()
    return (status, outData, outErr)
}

func probeServer(_ baseURL: String, timeout: TimeInterval = 2.0) -> (Bool, String) {
    let clean = baseURL.trimmingCharacters(in: .whitespacesAndNewlines).trimmingCharacters(in: CharacterSet(charactersIn: "/"))
    guard let url = URL(string: clean + "/api/agent/bridge/discover") else { return (false, "") }
    var req = URLRequest(url: url, timeoutInterval: timeout)
    req.httpMethod = "GET"
    let sem = DispatchSemaphore(value: 0)
    var ok = false
    var version = ""
    URLSession.shared.dataTask(with: req) { data, resp, _ in
        if let http = resp as? HTTPURLResponse, http.statusCode == 200,
           let d = data,
           let json = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
           (json["app"] as? String) == "mia" {
            ok = true
            version = (json["bridge_version"] as? String) ?? ""
        }
        sem.signal()
    }.resume()
    sem.wait()
    return (ok, version)
}

func discoverLANServer() -> String? {
    for candidate in LAN_CANDIDATES {
        let (ok, _) = probeServer(candidate, timeout: 1.5)
        if ok { return candidate }
    }
    return nil
}

func exchangeCode(serverURL: String, code: String, rootDir: String) -> (BridgeConfig?, String?) {
    let clean = serverURL.trimmingCharacters(in: .whitespacesAndNewlines).trimmingCharacters(in: CharacterSet(charactersIn: "/"))
    guard let url = URL(string: clean + "/api/agent/bridge/pair/exchange") else {
        return (nil, "Adresse du serveur invalide.")
    }
    let deviceName = Host.current().localizedName ?? ProcessInfo.processInfo.hostName
    let rootLabel = URL(fileURLWithPath: rootDir).lastPathComponent
    let bodyDict: [String: Any] = [
        "code": code.trimmingCharacters(in: .whitespacesAndNewlines),
        "device_name": deviceName,
        "os_name": "macOS \(ProcessInfo.processInfo.operatingSystemVersionString)",
        "root_label": rootLabel,
        "capabilities": detectLocalCapabilities(),
    ]
    guard let body = try? JSONSerialization.data(withJSONObject: bodyDict) else {
        return (nil, "Erreur interne de sérialisation.")
    }
    var req = URLRequest(url: url, timeoutInterval: 10)
    req.httpMethod = "POST"
    req.setValue("1", forHTTPHeaderField: "X-Mia")
    req.setValue("application/json", forHTTPHeaderField: "Content-Type")
    req.httpBody = body
    let sem = DispatchSemaphore(value: 0)
    var status = 0
    var outData = Data()
    var outErr: Error?
    URLSession.shared.dataTask(with: req) { data, resp, err in
        if let http = resp as? HTTPURLResponse { status = http.statusCode }
        if let d = data { outData = d }
        outErr = err
        sem.signal()
    }.resume()
    sem.wait()
    if let err = outErr {
        return (nil, "Impossible de joindre Mia (\(err.localizedDescription)). Vérifie le Wi-Fi local.")
    }
    guard let json = try? JSONSerialization.jsonObject(with: outData) as? [String: Any] else {
        return (nil, "Réponse inattendue du serveur (HTTP \(status)).")
    }
    if status != 200 {
        let detail = (json["detail"] as? String) ?? "Erreur HTTP \(status)"
        return (nil, detail)
    }
    guard let token = json["token"] as? String, let secret = json["secret"] as? String else {
        return (nil, "Réponse d'appairage incomplète.")
    }
    let userName = (json["user_name"] as? String) ?? ""
    let cfg = BridgeConfig(serverURL: clean, token: token, secret: secret, rootDir: rootDir, userName: userName, browserVisible: false)
    return (cfg, nil)
}

// MARK: - Path Security & Checkpoints & Diffs

func isSensitivePath(_ rel: String) -> Bool {
    let parts = rel.split(separator: "/").map(String.init)
    if parts.contains(where: { $0 == ".ssh" || $0 == ".gnupg" || $0 == ".aws" }) { return true }
    if parts.count >= 2 && parts[0] == ".git" && parts[1] == "config" { return true }
    guard let last = parts.last?.lowercased() else { return false }
    if FORBIDDEN_NAMES.contains(last) || last.hasPrefix(".env.") { return true }
    let ext = "." + ((last as NSString).pathExtension.lowercased())
    return FORBIDDEN_SUFFIXES.contains(ext)
}

func isSymlink(_ path: String) -> Bool {
    var st = Darwin.stat()
    if Darwin.lstat(path, &st) == 0 {
        return (st.st_mode & S_IFMT) == S_IFLNK
    }
    return false
}

func safePath(rootDir: String, relPath: String, allowRoot: Bool = false) throws -> URL {
    let trimmed = relPath.trimmingCharacters(in: .whitespacesAndNewlines)
    if trimmed.contains("\0") || trimmed.hasPrefix("/") || trimmed.hasPrefix("\\") {
        throw NSError(domain: "MiaBridge", code: 403, userInfo: [NSLocalizedDescriptionKey: "Chemin relatif invalide."])
    }
    if !allowRoot && (trimmed.isEmpty || trimmed == ".") {
        throw NSError(domain: "MiaBridge", code: 403, userInfo: [NSLocalizedDescriptionKey: "Chemin relatif vide."])
    }
    if isSensitivePath(trimmed) {
        throw NSError(domain: "MiaBridge", code: 403, userInfo: [NSLocalizedDescriptionKey: "Accès refusé au fichier sensible : \(trimmed)"])
    }
    let rootURL = URL(fileURLWithPath: rootDir).standardizedFileURL.resolvingSymlinksInPath()
    let parts = trimmed.split(separator: "/").map(String.init).filter { !$0.isEmpty && $0 != "." }
    if parts.contains("..") {
        throw NSError(domain: "MiaBridge", code: 403, userInfo: [NSLocalizedDescriptionKey: "Traversée de chemin interdite ('..')."])
    }
    var probe = rootURL
    var unresolvedTail: [String] = []
    var hitMissing = false
    for part in parts {
        probe = probe.appendingPathComponent(part)
        if isSymlink(probe.path) {
            let linkTarget = probe.resolvingSymlinksInPath()
            let rootPrefix = rootURL.path.hasSuffix("/") ? rootURL.path : rootURL.path + "/"
            if linkTarget.path != rootURL.path && !linkTarget.path.hasPrefix(rootPrefix) {
                throw NSError(domain: "MiaBridge", code: 403, userInfo: [NSLocalizedDescriptionKey: "Lien symbolique hors du dossier autorisé refusé."])
            }
        }
        if !hitMissing && !FileManager.default.fileExists(atPath: probe.path) {
            hitMissing = true
        }
        if hitMissing {
            unresolvedTail.append(part)
        }
    }
    var existingAncestor = rootURL
    let existingCount = parts.count - unresolvedTail.count
    for i in 0..<existingCount {
        existingAncestor = existingAncestor.appendingPathComponent(parts[i])
    }
    var finalURL = existingAncestor.resolvingSymlinksInPath()
    for part in unresolvedTail {
        finalURL = finalURL.appendingPathComponent(part)
    }
    finalURL = finalURL.standardizedFileURL
    let rootPrefix = rootURL.path.hasSuffix("/") ? rootURL.path : rootURL.path + "/"
    if !(allowRoot && finalURL.path == rootURL.path) && !finalURL.path.hasPrefix(rootPrefix) {
        throw NSError(domain: "MiaBridge", code: 403, userInfo: [NSLocalizedDescriptionKey: "Accès refusé hors du dossier autorisé."])
    }
    return finalURL
}

func listWorkspaceFiles(rootDir: String) -> [String] {
    var out: [String] = []
    let fm = FileManager.default
    let rootURL = URL(fileURLWithPath: rootDir).standardizedFileURL.resolvingSymlinksInPath()
    func walk(_ dirURL: URL, _ relPrefix: String) {
        if out.count >= 1500 { return }
        guard let names = try? fm.contentsOfDirectory(atPath: dirURL.path) else { return }
        for name in names.sorted() {
            if out.count >= 1500 { break }
            if name.hasPrefix(".") || SKIP_DIRS.contains(name) { continue }
            let full = dirURL.appendingPathComponent(name)
            if isSymlink(full.path) { continue }
            var isDir: ObjCBool = false
            guard fm.fileExists(atPath: full.path, isDirectory: &isDir) else { continue }
            let rel = relPrefix.isEmpty ? name : "\(relPrefix)/\(name)"
            if isDir.boolValue {
                walk(full, rel)
            } else {
                if !isSensitivePath(rel) {
                    out.append(rel)
                }
            }
        }
    }
    walk(rootURL, "")
    return out
}

func checkpointDir(rootDir: String) -> URL {
    let resolved = URL(fileURLWithPath: rootDir).standardizedFileURL.resolvingSymlinksInPath().path
    let key = String(sha256Hex(Data(resolved.utf8)).prefix(16))
    let d = CHECKPOINTS_ROOT.appendingPathComponent(key, isDirectory: true)
    try? FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
    return d
}

func loadCheckpointIndex(rootDir: String) -> [[String: Any]] {
    let idx = checkpointDir(rootDir: rootDir).appendingPathComponent("index.json")
    guard let data = try? Data(contentsOf: idx),
          let arr = try? JSONSerialization.jsonObject(with: data) as? [[String: Any]] else { return [] }
    return arr
}

func saveCheckpointIndex(rootDir: String, entries: [[String: Any]]) {
    let idx = checkpointDir(rootDir: rootDir).appendingPathComponent("index.json")
    if let data = try? JSONSerialization.data(withJSONObject: entries, options: [.prettyPrinted]) {
        try? data.write(to: idx, options: .atomic)
    }
}

func createCheckpoint(rootDir: String, label: String, auto: Bool, sourceDir: String? = nil) -> [String: Any] {
    let fm = FileManager.default
    let cpId = String(UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased().prefix(12))
    let cpBase = checkpointDir(rootDir: rootDir)
    let dest = cpBase.appendingPathComponent(cpId, isDirectory: true)
    let srcRoot = sourceDir ?? rootDir
    try? fm.createDirectory(at: dest, withIntermediateDirectories: true)
    var copied = 0
    for rel in listWorkspaceFiles(rootDir: srcRoot) {
        let srcFile = URL(fileURLWithPath: srcRoot).appendingPathComponent(rel)
        if let attrs = try? fm.attributesOfItem(atPath: srcFile.path),
           let sz = attrs[.size] as? Int, sz <= MAX_FILE_BYTES * 2 {
            let dstFile = dest.appendingPathComponent(rel)
            try? fm.createDirectory(at: dstFile.deletingLastPathComponent(), withIntermediateDirectories: true)
            try? fm.copyItem(at: srcFile, to: dstFile)
            copied += 1
        }
    }
    let entry: [String: Any] = [
        "id": cpId,
        "label": String((label.isEmpty ? "checkpoint" : label).prefix(120)),
        "auto": auto,
        "created": Date().timeIntervalSince1970,
        "files_count": copied,
    ]
    var entries = loadCheckpointIndex(rootDir: rootDir)
    entries.insert(entry, at: 0)
    let limit = auto ? MAX_AUTO_CHECKPOINTS : MAX_MANUAL_CHECKPOINTS
    let matching = entries.filter { (($0["auto"] as? Bool) ?? true) == auto }
    if matching.count > limit {
        let dropIds = Set(matching.dropFirst(limit).compactMap { $0["id"] as? String })
        entries.removeAll { dropIds.contains(($0["id"] as? String) ?? "") }
        for did in dropIds {
            try? fm.removeItem(at: cpBase.appendingPathComponent(did))
        }
    }
    saveCheckpointIndex(rootDir: rootDir, entries: entries)
    return entry
}

func restoreCheckpoint(rootDir: String, cpId: String) throws -> [String: Any] {
    let fm = FileManager.default
    let entries = loadCheckpointIndex(rootDir: rootDir)
    guard let match = entries.first(where: { ($0["id"] as? String) == cpId }) else {
        throw NSError(domain: "MiaBridge", code: 404, userInfo: [NSLocalizedDescriptionKey: "Checkpoint introuvable."])
    }
    let src = checkpointDir(rootDir: rootDir).appendingPathComponent(cpId, isDirectory: true)
    guard fm.fileExists(atPath: src.path) else {
        throw NSError(domain: "MiaBridge", code: 404, userInfo: [NSLocalizedDescriptionKey: "Données du checkpoint introuvables."])
    }
    let label = (match["label"] as? String) ?? cpId
    _ = createCheckpoint(rootDir: rootDir, label: "avant restauration (\(String(label.prefix(40))))", auto: true)
    var restored = 0
    if let enumerator = fm.enumerator(at: src, includingPropertiesForKeys: [.isRegularFileKey]) {
        for case let fileURL as URL in enumerator {
            if isSymlink(fileURL.path) { continue }
            guard (try? fileURL.resourceValues(forKeys: [URLResourceKey.isRegularFileKey]).isRegularFile) == true else { continue }
            let rel = fileURL.path.replacingOccurrences(of: src.path + "/", with: "")
            let target = try safePath(rootDir: rootDir, relPath: rel)
            try fm.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
            if fm.fileExists(atPath: target.path) { try? fm.removeItem(at: target) }
            try fm.copyItem(at: fileURL, to: target)
            restored += 1
        }
    }
    return ["restored": cpId, "label": label, "files_count": restored, "executed_on": "bridge"]
}

func computeLineDiff(before: String, after: String, path: String) -> (diff: String, added: Int, removed: Int) {
    let oldLines = before.isEmpty ? [] : before.split(separator: "\n", omittingEmptySubsequences: false).map(String.init)
    let newLines = after.isEmpty ? [] : after.split(separator: "\n", omittingEmptySubsequences: false).map(String.init)
    let diff = newLines.difference(from: oldLines)
    var added = 0
    var removed = 0
    var lines: [String] = ["--- \(path)", "+++ \(path)"]
    for change in diff {
        switch change {
        case .insert(let offset, let element, _):
            added += 1
            if lines.count < 160 { lines.append("+\(offset + 1): \(element)") }
        case .remove(let offset, let element, _):
            removed += 1
            if lines.count < 160 { lines.append("-\(offset + 1): \(element)") }
        }
    }
    return (lines.joined(separator: "\n").prefix(8000).description, added, removed)
}

// MARK: - Running Job Cancellation & Process Tracking

class RunningProcesses {
    static let shared = RunningProcesses()
    private let lock = NSLock()
    private var active: [String: Process] = [:]
    private var cancelledIds: Set<String> = []

    func register(jobId: String, proc: Process) {
        lock.lock()
        active[jobId] = proc
        let alreadyCancelled = cancelledIds.contains(jobId)
        lock.unlock()
        if alreadyCancelled && proc.isRunning {
            proc.terminate()
        }
    }

    func unregister(jobId: String) {
        lock.lock()
        active.removeValue(forKey: jobId)
        cancelledIds.remove(jobId)
        lock.unlock()
    }

    func activeJobIds() -> [String] {
        lock.lock()
        defer { lock.unlock() }
        return Array(active.keys)
    }

    func cancel(ids: [String]) {
        lock.lock()
        for id in ids {
            cancelledIds.insert(id)
            if let p = active[id], p.isRunning {
                p.terminate()
                DispatchQueue.global().asyncAfter(deadline: .now() + 0.5) {
                    if p.isRunning { Darwin.kill(p.processIdentifier, SIGKILL) }
                }
            }
        }
        lock.unlock()
    }
}

// MARK: - Seatbelt Sandbox & Command Execution

func splitCommandPOSIX(_ command: String) throws -> [String] {
    var args: [String] = []
    var current = ""
    var inSingle = false
    var inDouble = false
    var escaped = false
    var hasToken = false

    for ch in command {
        if escaped {
            current.append(ch)
            escaped = false
            hasToken = true
            continue
        }
        if inSingle {
            if ch == "'" { inSingle = false } else { current.append(ch) }
            hasToken = true
            continue
        }
        if ch == "\\" {
            escaped = true
            hasToken = true
            continue
        }
        if inDouble {
            if ch == "\"" { inDouble = false } else { current.append(ch) }
            hasToken = true
            continue
        }
        if ch == "'" { inSingle = true; hasToken = true; continue }
        if ch == "\"" { inDouble = true; hasToken = true; continue }
        if ch.isWhitespace {
            if hasToken {
                args.append(current)
                current = ""
                hasToken = false
            }
            continue
        }
        current.append(ch)
        hasToken = true
    }
    if inSingle || inDouble || escaped {
        throw NSError(domain: "MiaBridge", code: 400, userInfo: [NSLocalizedDescriptionKey: "Guillemets ou échappement non fermé dans la commande."])
    }
    if hasToken { args.append(current) }
    if args.contains(where: { $0 == "&&" || $0 == "||" || $0 == ";" || $0 == "|" }) {
        throw NSError(domain: "MiaBridge", code: 400, userInfo: [NSLocalizedDescriptionKey: "Exécute une commande à la fois (opérateurs shell && / ; / | désactivés pour l'isolation)."])
    }
    return args
}

func resolveBinary(_ name: String) -> String? {
    if name.contains("/") { return nil }
    if name.lowercased() == "git" {
        for g in ["/Library/Developer/CommandLineTools/usr/bin/git", "/Applications/Xcode.app/Contents/Developer/usr/bin/git", "/opt/homebrew/bin/git"] {
            if FileManager.default.isExecutableFile(atPath: g) { return g }
        }
    }
    let searchDirs = ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]
    for d in searchDirs {
        let p = "\(d)/\(name)"
        if FileManager.default.isExecutableFile(atPath: p) { return p }
    }
    if name.lowercased() == "blender", FileManager.default.isExecutableFile(atPath: "/Applications/Blender.app/Contents/MacOS/Blender") {
        return "/Applications/Blender.app/Contents/MacOS/Blender"
    }
    return nil
}

func realPathString(_ path: String) -> String {
    if let cstr = Darwin.realpath(path, nil) {
        defer { free(cstr) }
        return String(cString: cstr)
    }
    let url = URL(fileURLWithPath: path).standardizedFileURL
    let parent = url.deletingLastPathComponent().path
    if parent != path, let pcstr = Darwin.realpath(parent, nil) {
        defer { free(pcstr) }
        return URL(fileURLWithPath: String(cString: pcstr)).appendingPathComponent(url.lastPathComponent).path
    }
    return url.resolvingSymlinksInPath().path
}

func escSB(_ path: String) -> String {
    let resolved = realPathString(path)
    return resolved.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "\"", with: "\\\"")
}

func buildSeatbeltProfile(rootDir: String, tmpDir: String, binPath: String, allowPackageNetwork: Bool, allowLoopbackServer: Bool) -> String {
    let home = FileManager.default.homeDirectoryForCurrentUser.resolvingSymlinksInPath().path
    let denySubpaths = [
        "\(home)/.ssh", "\(home)/.gnupg", "\(home)/.aws", "\(home)/.kube", "\(home)/.config",
        "\(home)/.mia-bridge", "\(home)/Library/Keychains", "\(home)/Library/Cookies",
        "\(home)/Library/Mail", "\(home)/Library/Messages",
        "\(home)/Documents", "\(home)/Desktop", "\(home)/Downloads",
    ]
    let denyLiterals = [
        "\(home)/.mia-bridge.json", "\(home)/.mia-blender.json",
        "\(home)/.netrc", "\(home)/.npmrc", "\(home)/.pypirc",
        "\(home)/.zsh_history", "\(home)/.bash_history",
    ]
    let denyRules = (denySubpaths.map { "(deny file-read* (subpath \"\(escSB($0))\"))" }
        + denyLiterals.map { "(deny file-read* (literal \"\(escSB($0))\"))" }).joined(separator: "\n")

    let bpURL = URL(fileURLWithPath: binPath).resolvingSymlinksInPath()
    let prefixURL = bpURL.deletingLastPathComponent().lastPathComponent == "bin"
        ? bpURL.deletingLastPathComponent().deletingLastPathComponent()
        : bpURL.deletingLastPathComponent()

    var netRule = "(deny network*)"
    if allowPackageNetwork {
        netRule = "(allow network*)"
    } else if allowLoopbackServer {
        netRule = "(deny network*)\n(allow network-bind (local ip \"localhost:*\"))\n(allow network-inbound (local ip \"localhost:*\"))\n(allow network-outbound (remote ip \"localhost:*\"))"
    }

    return """
    (version 1)
    (deny default)
    (allow process-exec process-fork sysctl-read mach-lookup ipc-posix-shm)
    (allow file-read*)
    \(denyRules)
    (allow file-read* (subpath "\(escSB(rootDir))") (subpath "\(escSB(tmpDir))") (subpath "\(escSB(prefixURL.path))"))
    (allow file-write* (subpath "\(escSB(rootDir))") (subpath "\(escSB(tmpDir))") (literal "/dev/null") (literal "/dev/tty"))
    \(netRule)
    """
}

func isPackageInstallCommand(_ argv: [String]) -> Bool {
    guard let first = argv.first?.lowercased() else { return false }
    let bin = URL(fileURLWithPath: first).lastPathComponent
    if bin == "npm" && argv.contains(where: { $0 == "install" || $0 == "ci" || $0 == "i" }) { return true }
    if (bin == "pip" || bin == "pip3" || bin == "uv") && argv.contains("install") { return true }
    return false
}

func runSandboxedCommand(rootDir: String, payload: [String: Any], jobId: String) -> (Bool, [String: Any], String?) {
    let allowed = (payload["_allowed_bins"] as? [String]) ?? ["node", "npm", "npx", "python3", "python", "pytest", "pip", "pip3", "uv", "git", "blender"]
    var argv: [String] = []
    if let arr = payload["argv"] as? [String], !arr.isEmpty {
        argv = arr
    } else if let cmdStr = payload["command"] as? String, !cmdStr.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
        do { argv = try splitCommandPOSIX(cmdStr) } catch {
            return (false, ["executed_on": "bridge"], error.localizedDescription)
        }
    } else {
        return (false, ["executed_on": "bridge"], "Paramètre 'command' ou 'argv' requis.")
    }
    guard let rawBin = argv.first, !rawBin.isEmpty else {
        return (false, ["executed_on": "bridge"], "Commande vide.")
    }
    if rawBin.contains("/") {
        return (false, ["executed_on": "bridge"], "Nom d'exécutable simple uniquement (chemins '/' interdits).")
    }
    let allowedSet = Set(allowed.map { $0.lowercased() })
    guard allowedSet.contains(rawBin.lowercased()) else {
        return (false, ["executed_on": "bridge"], "Binaire '\(rawBin)' non autorisé (autorisés : \(allowed.joined(separator: ", "))).")
    }
    guard let resolvedBin = resolveBinary(rawBin) else {
        return (false, ["executed_on": "bridge"], "Exécutable introuvable sur ce Mac : \(rawBin)")
    }

    let pkgNet = isPackageInstallCommand(argv)
    argv[0] = resolvedBin
    let timeoutS = max(1, min(120, (payload["timeout_s"] as? Int) ?? 45))

    let fm = FileManager.default
    var beforeFiles: [String: Data] = [:]
    for rel in listWorkspaceFiles(rootDir: rootDir) {
        let p = URL(fileURLWithPath: rootDir).appendingPathComponent(rel)
        if let d = try? Data(contentsOf: p), d.count <= MAX_FILE_BYTES * 2 {
            beforeFiles[rel] = d
        }
    }

    let tmpDir = fm.temporaryDirectory.appendingPathComponent("mia-bridge-cmd-\(UUID().uuidString.prefix(8))", isDirectory: true)
    try? fm.createDirectory(at: tmpDir, withIntermediateDirectories: true)
    defer { try? fm.removeItem(at: tmpDir) }

    let profile = buildSeatbeltProfile(rootDir: rootDir, tmpDir: tmpDir.path, binPath: resolvedBin, allowPackageNetwork: pkgNet, allowLoopbackServer: false)
    let hasSandbox = fm.isExecutableFile(atPath: "/usr/bin/sandbox-exec")

    let proc = Process()
    if hasSandbox {
        proc.executableURL = URL(fileURLWithPath: "/usr/bin/sandbox-exec")
        proc.arguments = ["-p", profile] + argv
    } else {
        proc.executableURL = URL(fileURLWithPath: resolvedBin)
        proc.arguments = Array(argv.dropFirst())
    }
    proc.currentDirectoryURL = URL(fileURLWithPath: rootDir).resolvingSymlinksInPath()
    proc.environment = [
        "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
        "HOME": tmpDir.path,
        "TMPDIR": tmpDir.path,
        "npm_config_cache": tmpDir.appendingPathComponent("npm-cache").path,
        "PIP_CACHE_DIR": tmpDir.appendingPathComponent("pip-cache").path,
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    ]
    let outPipe = Pipe()
    let errPipe = Pipe()
    proc.standardOutput = outPipe
    proc.standardError = errPipe
    proc.standardInput = FileHandle.nullDevice

    do {
        try proc.run()
    } catch {
        return (false, ["executed_on": "bridge"], "Erreur d'exécution : \(error.localizedDescription)")
    }
    if !jobId.isEmpty { RunningProcesses.shared.register(jobId: jobId, proc: proc) }

    let doneSem = DispatchSemaphore(value: 0)
    var timedOut = false
    DispatchQueue.global().async {
        proc.waitUntilExit()
        doneSem.signal()
    }
    if doneSem.wait(timeout: .now() + .seconds(timeoutS)) == .timedOut {
        timedOut = true
        if proc.isRunning { proc.terminate() }
        Thread.sleep(forTimeInterval: 0.3)
        if proc.isRunning { Darwin.kill(proc.processIdentifier, SIGKILL) }
        _ = doneSem.wait(timeout: .now() + 2.0)
    }
    if !jobId.isEmpty { RunningProcesses.shared.unregister(jobId: jobId) }

    let stdout = String(data: outPipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
    let stderr = String(data: errPipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""

    if timedOut {
        return (false, [
            "ok": false,
            "exit_code": -1,
            "stdout": String(stdout.prefix(8000)),
            "stderr": String(stderr.prefix(8000)),
            "sandboxed": hasSandbox,
            "executed_on": "bridge",
        ], "Commande interrompue après \(timeoutS) s.")
    }

    var changed: [String] = []
    for rel in listWorkspaceFiles(rootDir: rootDir) {
        let p = URL(fileURLWithPath: rootDir).appendingPathComponent(rel)
        if let d = try? Data(contentsOf: p), d.count <= MAX_FILE_BYTES * 2, beforeFiles[rel] != d {
            changed.append(rel)
        }
    }
    if !changed.isEmpty {
        let snapDir = tmpDir.appendingPathComponent("pre", isDirectory: true)
        try? fm.createDirectory(at: snapDir, withIntermediateDirectories: true)
        for (rel, data) in beforeFiles {
            let sp = snapDir.appendingPathComponent(rel)
            try? fm.createDirectory(at: sp.deletingLastPathComponent(), withIntermediateDirectories: true)
            try? data.write(to: sp)
        }
        _ = createCheckpoint(rootDir: rootDir, label: "avant commande (\(rawBin))", auto: true, sourceDir: snapDir.path)
    }

    let ok = proc.terminationStatus == 0
    var resObj: [String: Any] = [
        "available": true,
        "ok": ok,
        "exit_code": Int(proc.terminationStatus),
        "returncode": Int(proc.terminationStatus),
        "stdout": String(stdout.prefix(20000)),
        "stderr": String(stderr.prefix(10000)),
        "changed_files": Array(changed.prefix(40)),
        "sandboxed": hasSandbox,
        "executed_on": "bridge",
    ]
    if !ok {
        resObj["error"] = stderr.isEmpty ? "Code de sortie \(proc.terminationStatus)" : String(stderr.prefix(800))
    }
    return (true, resObj, nil)
}

// MARK: - Local Loopback Dev Server Manager

class LocalDevServerManager {
    static let shared = LocalDevServerManager()
    private let lock = NSLock()
    private var proc: Process?
    private var port: Int = 0
    private var logsBuf: String = ""
    private var rootDir: String = ""
    private var tmpDir: URL?

    func activePort() -> Int {
        lock.lock()
        defer { lock.unlock() }
        return (proc?.isRunning == true) ? port : 0
    }

    func stop() -> [String: Any] {
        lock.lock()
        let p = proc
        let prevPort = port
        let td = tmpDir
        proc = nil
        port = 0
        tmpDir = nil
        lock.unlock()
        if let p = p, p.isRunning {
            p.terminate()
            Thread.sleep(forTimeInterval: 0.3)
            if p.isRunning { Darwin.kill(p.processIdentifier, SIGKILL) }
        }
        if let td = td { try? FileManager.default.removeItem(at: td) }
        return ["ok": true, "stopped": true, "port": prevPort, "executed_on": "bridge"]
    }

    private func probePort(_ p: Int) -> Bool {
        guard let url = URL(string: "http://127.0.0.1:\(p)/") else { return false }
        var req = URLRequest(url: url, timeoutInterval: 1.0)
        req.httpMethod = "GET"
        let sem = DispatchSemaphore(value: 0)
        var reachable = false
        URLSession.shared.dataTask(with: req) { _, resp, _ in
            if resp != nil { reachable = true }
            sem.signal()
        }.resume()
        _ = sem.wait(timeout: .now() + 1.2)
        return reachable
    }

    func status() -> [String: Any] {
        lock.lock()
        let running = (proc?.isRunning == true)
        let p = running ? port : 0
        let l = logsBuf
        lock.unlock()
        return [
            "ok": true,
            "running": running,
            "port": p,
            "url": running ? "http://127.0.0.1:\(p)" : "",
            "logs": String(l.suffix(4000)),
            "executed_on": "bridge",
        ]
    }

    func start(rootDir: String, payload: [String: Any]) -> (Bool, [String: Any], String?) {
        _ = stop()
        let allowed = (payload["_allowed_bins"] as? [String]) ?? ["node", "npm", "npx", "python3", "python"]
        let portVal = (payload["port"] as? Int) ?? 4173
        guard (1024...65535).contains(portVal) else {
            return (false, ["executed_on": "bridge"], "Port invalide (1024-65535).")
        }
        let cmdStr = (payload["command"] as? String) ?? "python3 -m http.server \(portVal) --bind 127.0.0.1"
        let waitS = max(1, min(15, (payload["wait_s"] as? Int) ?? 6))
        let argv: [String]
        do { argv = try splitCommandPOSIX(cmdStr) } catch {
            return (false, ["executed_on": "bridge"], error.localizedDescription)
        }
        guard let rawBin = argv.first, allowed.map({ $0.lowercased() }).contains(rawBin.lowercased()),
              let resolvedBin = resolveBinary(rawBin) else {
            return (false, ["executed_on": "bridge"], "Exécutable serveur non autorisé ou introuvable.")
        }

        let td = FileManager.default.temporaryDirectory.appendingPathComponent("mia-srv-\(UUID().uuidString.prefix(8))", isDirectory: true)
        try? FileManager.default.createDirectory(at: td, withIntermediateDirectories: true)
        let profile = buildSeatbeltProfile(rootDir: rootDir, tmpDir: td.path, binPath: resolvedBin, allowPackageNetwork: false, allowLoopbackServer: true)
        let hasSandbox = FileManager.default.isExecutableFile(atPath: "/usr/bin/sandbox-exec")

        let p = Process()
        if hasSandbox {
            p.executableURL = URL(fileURLWithPath: "/usr/bin/sandbox-exec")
            p.arguments = ["-p", profile, resolvedBin] + Array(argv.dropFirst())
        } else {
            p.executableURL = URL(fileURLWithPath: resolvedBin)
            p.arguments = Array(argv.dropFirst())
        }
        p.currentDirectoryURL = URL(fileURLWithPath: rootDir).resolvingSymlinksInPath()
        p.environment = [
            "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
            "HOME": td.path,
            "TMPDIR": td.path,
            "HOST": "127.0.0.1",
            "PORT": "\(portVal)",
            "LANG": "C.UTF-8",
        ]
        let outPipe = Pipe()
        p.standardOutput = outPipe
        p.standardError = outPipe
        p.standardInput = FileHandle.nullDevice
        outPipe.fileHandleForReading.readabilityHandler = { [weak self] h in
            let d = h.availableData
            guard !d.isEmpty, let s = String(data: d, encoding: .utf8), let self = self else { return }
            self.lock.lock()
            self.logsBuf = String((self.logsBuf + s).suffix(12000))
            self.lock.unlock()
        }

        do {
            try p.run()
        } catch {
            try? FileManager.default.removeItem(at: td)
            return (false, ["executed_on": "bridge"], "Impossible de démarrer le serveur : \(error.localizedDescription)")
        }

        lock.lock()
        proc = p
        port = portVal
        logsBuf = ""
        self.rootDir = rootDir
        tmpDir = td
        lock.unlock()

        let deadline = Date().addingTimeInterval(TimeInterval(waitS))
        var ready = false
        while Date() < deadline && p.isRunning {
            if probePort(portVal) {
                ready = true
                break
            }
            Thread.sleep(forTimeInterval: 0.25)
        }
        if !p.isRunning {
            let st = status()
            _ = stop()
            return (false, st, "Le serveur local s'est arrêté immédiatement : \(st["logs"] ?? "")")
        }
        return (true, [
            "ok": true,
            "running": true,
            "ready": ready,
            "port": portVal,
            "url": "http://127.0.0.1:\(portVal)",
            "logs": String(logsBuf.suffix(2000)),
            "sandboxed": hasSandbox,
            "executed_on": "bridge",
        ], nil)
    }
}

// MARK: - Lightweight Internal Static HTTP Server for browser_check

class EphemeralStaticServer {
    private var proc: Process?
    private(set) var port: Int = 0

    func start(directory: String) -> Bool {
        guard let py = resolveBinary("python3") else { return false }
        let code = """
        import functools, http.server, socketserver, sys
        class Q(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *a): pass
        h = functools.partial(Q, directory=sys.argv[1])
        with socketserver.TCPServer(("127.0.0.1", 0), h) as s:
            print(s.server_address[1], flush=True)
            s.serve_forever()
        """
        let p = Process()
        p.executableURL = URL(fileURLWithPath: py)
        p.arguments = ["-c", code, directory]
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = FileHandle.nullDevice
        guard (try? p.run()) != nil else { return false }
        proc = p
        let deadline = Date().addingTimeInterval(4.0)
        var acc = Data()
        while Date() < deadline && p.isRunning {
            let d = pipe.fileHandleForReading.availableData
            if !d.isEmpty {
                acc.append(d)
                if let str = String(data: acc, encoding: .utf8), let first = str.split(separator: "\n").first, let portNum = Int(first.trimmingCharacters(in: .whitespacesAndNewlines)) {
                    port = portNum
                    return true
                }
            }
            Thread.sleep(forTimeInterval: 0.05)
        }
        stop()
        return false
    }

    func stop() {
        if let p = proc, p.isRunning {
            p.terminate()
            Thread.sleep(forTimeInterval: 0.1)
            if p.isRunning { Darwin.kill(p.processIdentifier, SIGKILL) }
        }
        proc = nil
        port = 0
    }
}

// MARK: - Local Chrome CDP Browser Engine (Headless & Visible Shared Profile)

let BROWSER_CANDIDATES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
]

func findLocalChromium() -> String? {
    BROWSER_CANDIDATES.first { FileManager.default.isExecutableFile(atPath: $0) }
}

func detectLocalCapabilities() -> [String] {
    var caps = ["files", "commands", "sandbox", "checkpoints", "local_server", "ping", "macos-native"]
    if findLocalChromium() != nil {
        caps.append(contentsOf: ["browser", "browser_visible", "browser_check"])
    }
    return caps
}

func isBlockedBrowserURL(_ raw: String, allowedLoopbackPort: Int = 0) -> Bool {
    let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    if trimmed.lowercased() == "about:blank" { return false }
    guard let url = URL(string: trimmed), let scheme = url.scheme?.lowercased() else { return true }
    if scheme != "http" && scheme != "https" { return true }
    guard let host = url.host?.lowercased(), !host.isEmpty else { return true }
    if allowedLoopbackPort > 0 && scheme == "http" && (host == "127.0.0.1" || host == "localhost") && url.port == allowedLoopbackPort {
        return false
    }
    if host == "localhost" || host == "ip6-localhost" || host.hasSuffix(".local") || host.hasSuffix(".internal") || host.hasSuffix(".lan") {
        return true
    }
    let parts = host.split(separator: ".").compactMap { Int($0) }
    if parts.count == 4 {
        let (a, b) = (parts[0], parts[1])
        if a == 127 || a == 10 || a == 0 { return true }
        if a == 169 && b == 254 { return true }
        if a == 172 && (16...31).contains(b) { return true }
        if a == 192 && b == 168 { return true }
    }
    if host == "::1" || host.hasPrefix("fe80:") || host.hasPrefix("fc") || host.hasPrefix("fd") { return true }
    return false
}

let BRIDGE_EXTRACT_JS = #"""
(() => {
  const isVisible = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05;
  };
  const sel = 'a[href], button, input, select, textarea, [role="button"], [role="link"], [role="tab"], [role="menuitem"], [role="checkbox"], [role="radio"]';
  const nodes = Array.from(document.querySelectorAll(sel));
  document.querySelectorAll('[data-mia-ref]').forEach(n => n.removeAttribute('data-mia-ref'));
  const items = [];
  let idx = 0;
  for (const el of nodes) {
    if (items.length >= 60) break;
    if (!isVisible(el)) continue;
    idx += 1;
    const ref = 'e' + idx;
    el.setAttribute('data-mia-ref', ref);
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    const role = el.getAttribute('role') || (tag === 'a' ? 'link' : tag === 'button' ? 'button' : tag);
    const label = (
      el.getAttribute('aria-label') ||
      el.getAttribute('placeholder') ||
      el.innerText ||
      el.getAttribute('title') ||
      el.getAttribute('name') ||
      ''
    ).replace(/\s+/g, ' ').trim().slice(0, 90);
    const isPassword = type === 'password';
    let val = '';
    if (!isPassword && (tag === 'input' || tag === 'textarea' || tag === 'select')) {
      if (type === 'checkbox' || type === 'radio') val = el.checked ? 'checked' : 'unchecked';
      else val = String(el.value || '').slice(0, 80);
    }
    const href = tag === 'a' ? String(el.getAttribute('href') || '').slice(0, 120) : '';
    items.push({ ref, role, tag, type, label, value: val, href, is_submit: type === 'submit' || (tag === 'button' && (!type || type === 'submit')) });
  }
  const nav = performance.getEntriesByType && performance.getEntriesByType('navigation')[0];
  const httpStatus = nav && typeof nav.responseStatus === 'number' && nav.responseStatus > 0 ? nav.responseStatus : null;
  const bodyText = (document.body ? document.body.innerText : '').replace(/\n{3,}/g, '\n\n').trim().slice(0, 3200);
  return {
    url: location.href,
    title: (document.title || '').slice(0, 160),
    http_status: httpStatus,
    elements: items,
    text: bodyText,
  };
})()
"""#

class LocalChromeCDP {
    static let shared = LocalChromeCDP()
    private let lock = NSLock()
    private var proc: Process?
    private let port: Int = 9244
    private var activeTargetId: String = ""
    private var msgId: Int = 1
    var visibleMode: Bool = false
    private var runningVisible: Bool = false

    func profileDir() -> URL {
        CONFIG_DIR.appendingPathComponent("chrome-profile", isDirectory: true)
    }

    private func httpGetJSON(_ path: String, method: String = "GET") -> Any? {
        guard let url = URL(string: "http://127.0.0.1:\(port)\(path)") else { return nil }
        var req = URLRequest(url: url, timeoutInterval: 5)
        req.httpMethod = method
        let sem = DispatchSemaphore(value: 0)
        var out: Any?
        URLSession.shared.dataTask(with: req) { data, _, _ in
            if let d = data { out = try? JSONSerialization.jsonObject(with: d) }
            sem.signal()
        }.resume()
        sem.wait()
        return out
    }

    private func listPageTargets() -> [[String: Any]] {
        guard let arr = httpGetJSON("/json/list") as? [[String: Any]] else { return [] }
        return arr.filter { ($0["type"] as? String) == "page" && ($0["webSocketDebuggerUrl"] as? String) != nil }
    }

    func stop() {
        if let p = proc, p.isRunning {
            p.terminate()
            Thread.sleep(forTimeInterval: 0.35)
            if p.isRunning { Darwin.kill(p.processIdentifier, SIGKILL) }
        }
        proc = nil
        activeTargetId = ""
    }

    func focusWindow() {
        if let p = proc, p.isRunning {
            DispatchQueue.main.async {
                NSRunningApplication(processIdentifier: p.processIdentifier)?.activate(options: [.activateAllWindows])
            }
        }
    }

    private func ensureRunning(visible: Bool) throws {
        if proc?.isRunning == true, runningVisible == visible, !listPageTargets().isEmpty { return }
        var preservedURL = ""
        if proc?.isRunning == true, let found = listPageTargets().first(where: { ($0["id"] as? String) == activeTargetId }) {
            preservedURL = (found["url"] as? String) ?? ""
        }
        stop()
        guard let chromeBin = findLocalChromium() else {
            throw NSError(domain: "MiaBridge", code: 404, userInfo: [NSLocalizedDescriptionKey: "Aucun navigateur Chrome/Brave/Chromium trouvé sur ce Mac."])
        }
        try FileManager.default.createDirectory(at: profileDir(), withIntermediateDirectories: true)
        var launchArgs = [
            "--remote-debugging-port=\(port)",
            "--remote-debugging-address=127.0.0.1",
            "--user-data-dir=\(profileDir().path)",
            "--no-first-run",
            "--no-default-browser-check",
            "--window-size=1280,840",
        ]
        if !visible {
            launchArgs.append(contentsOf: ["--headless=new", "--disable-gpu"])
        }
        launchArgs.append(preservedURL.hasPrefix("http") ? preservedURL : "about:blank")

        let p = Process()
        p.executableURL = URL(fileURLWithPath: chromeBin)
        p.arguments = launchArgs
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        try p.run()
        proc = p
        runningVisible = visible
        for _ in 0..<35 {
            let targets = listPageTargets()
            if let first = targets.first, let id = first["id"] as? String {
                activeTargetId = id
                if preservedURL.hasPrefix("http") { Thread.sleep(forTimeInterval: 1.0) }
                return
            }
            Thread.sleep(forTimeInterval: 0.25)
        }
        throw NSError(domain: "MiaBridge", code: 500, userInfo: [NSLocalizedDescriptionKey: "Chrome local n'a pas démarré à temps sur le port CDP."])
    }

    private func activeTarget(visible: Bool) throws -> [String: Any] {
        try ensureRunning(visible: visible)
        let targets = listPageTargets()
        if let found = targets.first(where: { ($0["id"] as? String) == activeTargetId }) { return found }
        if let first = targets.first, let id = first["id"] as? String {
            activeTargetId = id
            return first
        }
        if let created = httpGetJSON("/json/new?about:blank", method: "PUT") as? [String: Any],
           let id = created["id"] as? String {
            activeTargetId = id
            return created
        }
        throw NSError(domain: "MiaBridge", code: 500, userInfo: [NSLocalizedDescriptionKey: "Aucun onglet CDP actif disponible."])
    }

    private func cdpCall(wsURL: String, method: String, params: [String: Any] = [:], timeout: TimeInterval = 20) throws -> [String: Any] {
        guard let url = URL(string: wsURL) else {
            throw NSError(domain: "MiaBridge", code: 400, userInfo: [NSLocalizedDescriptionKey: "URL WebSocket CDP invalide"])
        }
        let ws = URLSession.shared.webSocketTask(with: url)
        ws.resume()
        defer { ws.cancel(with: .normalClosure, reason: nil) }
        msgId += 1
        let targetId = msgId
        let reqObj: [String: Any] = ["id": targetId, "method": method, "params": params]
        let reqData = try JSONSerialization.data(withJSONObject: reqObj)
        let reqStr = String(data: reqData, encoding: .utf8) ?? "{}"
        let sendSem = DispatchSemaphore(value: 0)
        var sendErr: Error?
        ws.send(.string(reqStr)) { err in sendErr = err; sendSem.signal() }
        _ = sendSem.wait(timeout: .now() + 5)
        if let err = sendErr { throw err }

        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            let recvSem = DispatchSemaphore(value: 0)
            var msgResult: Result<URLSessionWebSocketTask.Message, Error>?
            ws.receive { r in msgResult = r; recvSem.signal() }
            if recvSem.wait(timeout: .now() + max(1.0, deadline.timeIntervalSinceNow)) == .timedOut {
                throw NSError(domain: "MiaBridge", code: 504, userInfo: [NSLocalizedDescriptionKey: "Délai CDP dépassé pour \(method)"])
            }
            guard let res = msgResult else { continue }
            switch res {
            case .failure(let err):
                throw err
            case .success(let message):
                var data: Data?
                if case .string(let s) = message { data = s.data(using: .utf8) }
                else if case .data(let d) = message { data = d }
                guard let d = data, let json = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else { continue }
                if (json["id"] as? Int) == targetId {
                    if let errObj = json["error"] as? [String: Any] {
                        let emsg = (errObj["message"] as? String) ?? "Erreur CDP"
                        throw NSError(domain: "MiaBridge", code: 500, userInfo: [NSLocalizedDescriptionKey: emsg])
                    }
                    return (json["result"] as? [String: Any]) ?? [:]
                }
            @unknown default:
                break
            }
        }
        throw NSError(domain: "MiaBridge", code: 504, userInfo: [NSLocalizedDescriptionKey: "Délai CDP dépassé"])
    }

    private func evalJS(wsURL: String, expr: String) throws -> Any? {
        let res = try cdpCall(wsURL: wsURL, method: "Runtime.evaluate", params: [
            "expression": expr,
            "returnByValue": true,
            "awaitPromise": true,
        ])
        if let exc = res["exceptionDetails"] as? [String: Any] {
            let txt = (exc["text"] as? String) ?? "Erreur JS"
            throw NSError(domain: "MiaBridge", code: 500, userInfo: [NSLocalizedDescriptionKey: txt])
        }
        let resultObj = res["result"] as? [String: Any]
        return resultObj?["value"]
    }

    private func snapshot(wsURL: String) throws -> ([String: Any], String?) {
        var snap = (try? evalJS(wsURL: wsURL, expr: BRIDGE_EXTRACT_JS)) as? [String: Any] ?? [
            "url": "", "title": "", "elements": [], "text": "",
        ]
        let targets = listPageTargets()
        var tabs: [[String: Any]] = []
        for (idx, t) in targets.enumerated() {
            tabs.append([
                "index": idx,
                "url": String(((t["url"] as? String) ?? "").prefix(160)),
                "title": String(((t["title"] as? String) ?? "").prefix(80)),
                "active": (t["id"] as? String) == activeTargetId,
            ])
        }
        snap["tabs"] = tabs
        snap["downloads"] = []
        snap["visible"] = runningVisible
        var b64: String?
        if let shot = try? cdpCall(wsURL: wsURL, method: "Page.captureScreenshot", params: ["format": "jpeg", "quality": 70], timeout: 10),
           let data = shot["data"] as? String {
            b64 = data
            snap["has_screenshot"] = true
        }
        return (snap, b64)
    }

    func execute(_ payload: [String: Any]) -> (Bool, [String: Any], String?) {
        lock.lock()
        defer { lock.unlock() }
        let action = (payload["action"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        if let vis = payload["visible"] as? Bool {
            visibleMode = vis
        }
        if action == "close" {
            stop()
            return (true, ["ok": true, "closed": true, "executed_on": "bridge"], nil)
        }
        if action == "focus" {
            focusWindow()
            return (true, ["ok": true, "focused": true, "visible": runningVisible, "executed_on": "bridge"], nil)
        }
        if action == "set_mode" {
            do {
                let target = try activeTarget(visible: visibleMode)
                if (payload["focus"] as? Bool) == true && visibleMode {
                    focusWindow()
                }
                let ws = target["webSocketDebuggerUrl"] as! String
                let (snap, b64) = try snapshot(wsURL: ws)
                var out: [String: Any] = ["ok": true, "visible": runningVisible, "snapshot": snap, "executed_on": "bridge"]
                if let b64 = b64 { out["screenshot_b64"] = b64 }
                return (true, out, nil)
            } catch {
                return (false, ["error_kind": "recoverable", "executed_on": "bridge"], error.localizedDescription)
            }
        }
        if action == "restart" {
            stop()
            do {
                let t = try activeTarget(visible: visibleMode)
                let ws = t["webSocketDebuggerUrl"] as! String
                let (snap, b64) = try snapshot(wsURL: ws)
                var out: [String: Any] = ["ok": true, "snapshot": snap, "executed_on": "bridge"]
                if let b64 = b64 { out["screenshot_b64"] = b64 }
                return (true, out, nil)
            } catch {
                return (false, ["error_kind": "recoverable", "executed_on": "bridge"], error.localizedDescription)
            }
        }
        do {
            var target = try activeTarget(visible: visibleMode)
            var ws = target["webSocketDebuggerUrl"] as! String
            let managedPort = LocalDevServerManager.shared.activePort()
            if action == "reset" {
                let oldId = activeTargetId
                if let created = httpGetJSON("/json/new?about:blank", method: "PUT") as? [String: Any],
                   let newId = created["id"] as? String,
                   let newWs = created["webSocketDebuggerUrl"] as? String {
                    activeTargetId = newId
                    ws = newWs
                    _ = httpGetJSON("/json/close/\(oldId)")
                } else {
                    _ = try cdpCall(wsURL: ws, method: "Page.navigate", params: ["url": "about:blank"])
                }
                Thread.sleep(forTimeInterval: 0.2)
            } else if action == "open" {
                let url = (payload["url"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                if isBlockedBrowserURL(url, allowedLoopbackPort: managedPort) {
                    return (false, ["error_kind": "permanent", "executed_on": "bridge"], "URL bloquée par la politique réseau (privée/locale ou protocole interdit).")
                }
                _ = try cdpCall(wsURL: ws, method: "Page.navigate", params: ["url": url])
                Thread.sleep(forTimeInterval: 1.8)
            } else if action == "back" {
                _ = try evalJS(wsURL: ws, expr: "history.back(); true")
                Thread.sleep(forTimeInterval: 1.0)
            } else if action == "scroll" {
                let dir = (payload["direction"] as? String) == "up" ? -600 : 600
                _ = try evalJS(wsURL: ws, expr: "window.scrollBy(0, \(dir)); true")
                Thread.sleep(forTimeInterval: 0.35)
            } else if action == "wait" {
                let ms = min(5000, max(200, (payload["ms"] as? Int) ?? 1200))
                Thread.sleep(forTimeInterval: Double(ms) / 1000.0)
            } else if action == "click" {
                let ref = (payload["element"] as? String ?? "").replacingOccurrences(of: "\"", with: "")
                let js = "(() => { const el = document.querySelector('[data-mia-ref=\"\(ref)\"]'); if (!el) return false; el.scrollIntoView({block:'center'}); el.click(); return true; })()"
                let okClick = (try evalJS(wsURL: ws, expr: js) as? Bool) ?? false
                if !okClick { return (false, ["error_kind": "recoverable", "executed_on": "bridge"], "Élément \(ref) introuvable sur la page.") }
                Thread.sleep(forTimeInterval: 0.9)
            } else if action == "fill" {
                let ref = (payload["element"] as? String ?? "").replacingOccurrences(of: "\"", with: "")
                let textData = try JSONSerialization.data(withJSONObject: [payload["texte"] as? String ?? ""])
                let textArr = String(data: textData, encoding: .utf8) ?? "[\"\"]"
                let js = "(() => { const el = document.querySelector('[data-mia-ref=\"\(ref)\"]'); if (!el) return false; el.focus(); el.value = \(textArr)[0]; el.dispatchEvent(new Event('input', {bubbles:true})); el.dispatchEvent(new Event('change', {bubbles:true})); return true; })()"
                let okFill = (try evalJS(wsURL: ws, expr: js) as? Bool) ?? false
                if !okFill { return (false, ["error_kind": "recoverable", "executed_on": "bridge"], "Champ \(ref) introuvable sur la page.") }
                Thread.sleep(forTimeInterval: 0.3)
            } else if action == "select" {
                let ref = (payload["element"] as? String ?? "").replacingOccurrences(of: "\"", with: "")
                let valData = try JSONSerialization.data(withJSONObject: [payload["valeur"] as? String ?? ""])
                let valArr = String(data: valData, encoding: .utf8) ?? "[\"\"]"
                let js = "(() => { const el = document.querySelector('[data-mia-ref=\"\(ref)\"]'); if (!el) return false; el.value = \(valArr)[0]; el.dispatchEvent(new Event('change', {bubbles:true})); return true; })()"
                let okSel = (try evalJS(wsURL: ws, expr: js) as? Bool) ?? false
                if !okSel { return (false, ["error_kind": "recoverable", "executed_on": "bridge"], "Sélecteur \(ref) introuvable.") }
            } else if action == "new_tab" {
                let url = (payload["url"] as? String ?? "about:blank").trimmingCharacters(in: .whitespacesAndNewlines)
                if !url.isEmpty && isBlockedBrowserURL(url, allowedLoopbackPort: managedPort) {
                    return (false, ["error_kind": "permanent", "executed_on": "bridge"], "URL bloquée par la politique réseau.")
                }
                if let created = httpGetJSON("/json/new?about:blank", method: "PUT") as? [String: Any],
                   let newId = created["id"] as? String,
                   let newWs = created["webSocketDebuggerUrl"] as? String {
                    activeTargetId = newId
                    ws = newWs
                    if !url.isEmpty && url.lowercased() != "about:blank" {
                        _ = try cdpCall(wsURL: ws, method: "Page.navigate", params: ["url": url])
                        Thread.sleep(forTimeInterval: 1.5)
                    }
                }
            } else if action == "switch_tab" {
                let idx = (payload["onglet"] as? Int) ?? 0
                let targets = listPageTargets()
                guard idx >= 0 && idx < targets.count, let tid = targets[idx]["id"] as? String else {
                    return (false, ["error_kind": "recoverable", "executed_on": "bridge"], "Onglet introuvable.")
                }
                activeTargetId = tid
                _ = httpGetJSON("/json/activate/\(tid)")
                target = targets[idx]
                ws = target["webSocketDebuggerUrl"] as! String
            } else if action == "close_tab" {
                let targets = listPageTargets()
                if targets.count > 1 {
                    let oldId = activeTargetId
                    if let next = targets.first(where: { ($0["id"] as? String) != oldId }), let nid = next["id"] as? String, let nws = next["webSocketDebuggerUrl"] as? String {
                        activeTargetId = nid
                        ws = nws
                        _ = httpGetJSON("/json/close/\(oldId)")
                    }
                }
            } else if action != "tabs" && action != "screenshot" && action != "snapshot" {
                return (false, ["error_kind": "permanent", "unsupported": true, "executed_on": "bridge"], "Action navigateur '\(action)' non prise en charge.")
            }

            let (snap, b64) = try snapshot(wsURL: ws)
            var out: [String: Any] = ["ok": true, "snapshot": snap, "executed_on": "bridge"]
            if let b64 = b64 { out["screenshot_b64"] = b64 }
            return (true, out, nil)
        } catch {
            stop()
            return (false, ["error_kind": "recoverable", "executed_on": "bridge"], "Chrome Mac CDP : \(error.localizedDescription)")
        }
    }

    func runBrowserCheck(rootDir: String, payload: [String: Any]) -> [String: Any] {
        guard findLocalChromium() != nil else {
            return ["available": false, "passed": false, "executed_on": "bridge", "error": "Aucun navigateur Chrome/Brave/Chromium trouvé sur ce Mac."]
        }
        let fm = FileManager.default
        let useRoot = (payload["use_root"] as? Bool) ?? true
        let siteDir: String
        var cleanupDir: URL?
        if useRoot {
            siteDir = URL(fileURLWithPath: rootDir).standardizedFileURL.resolvingSymlinksInPath().path
        } else if let zipB64 = payload["site_zip_b64"] as? String, let zipData = Data(base64Encoded: zipB64) {
            let td = fm.temporaryDirectory.appendingPathComponent("mia-check-\(UUID().uuidString.prefix(8))", isDirectory: true)
            let zf = td.appendingPathComponent("site.zip")
            let sd = td.appendingPathComponent("site", isDirectory: true)
            try? fm.createDirectory(at: sd, withIntermediateDirectories: true)
            try? zipData.write(to: zf)
            let uz = Process()
            uz.executableURL = URL(fileURLWithPath: "/usr/bin/unzip")
            uz.arguments = ["-qq", "-o", zf.path, "-d", sd.path]
            try? uz.run()
            uz.waitUntilExit()
            siteDir = sd.path
            cleanupDir = td
        } else {
            return ["available": false, "passed": false, "executed_on": "bridge", "error": "Archive du site manquante."]
        }
        defer { if let c = cleanupDir { try? fm.removeItem(at: c) } }

        let indexPath = URL(fileURLWithPath: siteDir).appendingPathComponent("index.html").path
        guard fm.fileExists(atPath: indexPath) else {
            return [
                "available": true,
                "passed": false,
                "results": [["name": "ouverture (Mac)", "pass": false, "error": "index.html introuvable dans le dossier du projet."]],
                "screenshots": [String: String](),
                "via": "bridge-chrome-cdp",
                "executed_on": "bridge",
            ]
        }

        let srv = EphemeralStaticServer()
        guard srv.start(directory: siteDir) else {
            return ["available": false, "passed": false, "executed_on": "bridge", "error": "Impossible de démarrer le serveur de vérification local."]
        }
        defer { srv.stop() }
        let origin = "http://127.0.0.1:\(srv.port)"

        let viewports = (payload["viewports"] as? [String]) ?? ["ordinateur"]
        let vpMap: [String: (Int, Int)] = ["ordinateur": (1280, 800), "mobile": (390, 844)]
        let steps = (payload["steps"] as? [[String: Any]]) ?? []
        let captureShots = (payload["capture_screenshots"] as? Bool) ?? true

        lock.lock()
        defer { lock.unlock() }
        var results: [[String: Any]] = []
        var screenshots: [String: String] = [:]

        do {
            let target = try activeTarget(visible: visibleMode)
            let ws = target["webSocketDebuggerUrl"] as! String
            _ = try? cdpCall(wsURL: ws, method: "Page.addScriptToEvaluateOnNewDocument", params: [
                "source": "window.__miaErrs=[]; window.addEventListener('error', e => window.__miaErrs.push(String(e.message || e.error))); window.addEventListener('unhandledrejection', e => window.__miaErrs.push(String(e.reason)));",
            ])

            for label in viewports {
                let (w, h) = vpMap[label] ?? (1280, 800)
                _ = try? cdpCall(wsURL: ws, method: "Emulation.setDeviceMetricsOverride", params: [
                    "width": w, "height": h, "deviceScaleFactor": 1, "mobile": label == "mobile",
                ])
                _ = try cdpCall(wsURL: ws, method: "Page.navigate", params: ["url": "\(origin)/index.html"])
                Thread.sleep(forTimeInterval: 0.9)
                results.append(["name": "\(label) : ouverture (Mac Chrome)", "pass": true])

                for (idx, st) in steps.prefix(12).enumerated() {
                    let op = (st["action"] as? String) ?? ""
                    let sel = (st["selector"] as? String) ?? ""
                    let val = (st["value"] as? String) ?? ""
                    let sname = (st["name"] as? String) ?? "étape \(idx + 1)"
                    let selJson = String(data: (try? JSONSerialization.data(withJSONObject: [sel])) ?? Data("[\"\"]".utf8), encoding: .utf8) ?? "[\"\"]"
                    let valJson = String(data: (try? JSONSerialization.data(withJSONObject: [val])) ?? Data("[\"\"]".utf8), encoding: .utf8) ?? "[\"\"]"

                    var stepOK = true
                    var stepErr = ""
                    if op == "wait" {
                        let ms = min(3000, max(50, Int(val) ?? 400))
                        Thread.sleep(forTimeInterval: Double(ms) / 1000.0)
                    } else if op == "reload" {
                        _ = try? cdpCall(wsURL: ws, method: "Page.reload")
                        Thread.sleep(forTimeInterval: 0.7)
                    } else {
                        let jsExpr = """
                        (() => {
                          const sel = \(selJson)[0];
                          const val = \(valJson)[0];
                          const op = "\(op)";
                          if (op === 'expect_count') {
                            const n = document.querySelectorAll(sel).length;
                            return n === parseInt(val || '0', 10) ? {ok:true} : {ok:false, err:'attendu ' + val + ', trouvé ' + n};
                          }
                          const el = document.querySelector(sel);
                          if (!el) return {ok:false, err:'sélecteur introuvable : ' + sel};
                          if (op === 'click') { el.click(); return {ok:true}; }
                          if (op === 'fill') { el.focus(); el.value = val; el.dispatchEvent(new Event('input', {bubbles:true})); el.dispatchEvent(new Event('change', {bubbles:true})); return {ok:true}; }
                          if (op === 'press') { el.dispatchEvent(new KeyboardEvent('keydown', {key:val, bubbles:true})); return {ok:true}; }
                          if (op === 'expect_visible') {
                            const r = el.getBoundingClientRect();
                            return (r.width > 0 && r.height > 0 && getComputedStyle(el).display !== 'none') ? {ok:true} : {ok:false, err:'élément masqué'};
                          }
                          if (op === 'expect_text') {
                            return (el.innerText || el.textContent || '').includes(val) ? {ok:true} : {ok:false, err:'texte absent : ' + val};
                          }
                          return {ok:false, err:'opération inconnue'};
                        })()
                        """
                        if let out = (try? evalJS(wsURL: ws, expr: jsExpr)) as? [String: Any] {
                            stepOK = (out["ok"] as? Bool) ?? false
                            stepErr = (out["err"] as? String) ?? ""
                        } else {
                            stepOK = false
                            stepErr = "Échec évaluation étape"
                        }
                        Thread.sleep(forTimeInterval: 0.2)
                    }
                    var r: [String: Any] = ["name": "\(label) : \(sname)", "pass": stepOK]
                    if !stepOK { r["error"] = stepErr }
                    results.append(r)
                }

                let errs = ((try? evalJS(wsURL: ws, expr: "window.__miaErrs || []")) as? [String]) ?? []
                var jsRow: [String: Any] = ["name": "\(label) : JavaScript", "pass": errs.isEmpty]
                if !errs.isEmpty { jsRow["error"] = errs.prefix(6).joined(separator: "\n") }
                results.append(jsRow)

                if captureShots,
                   let shot = try? cdpCall(wsURL: ws, method: "Page.captureScreenshot", params: ["format": "jpeg", "quality": 68], timeout: 8),
                   let data = shot["data"] as? String {
                    screenshots[label] = "data:image/jpeg;base64," + data
                }
            }
            _ = try? cdpCall(wsURL: ws, method: "Emulation.clearDeviceMetricsOverride")
            let passed = results.allSatisfy { ($0["pass"] as? Bool) == true }
            return [
                "available": true,
                "passed": passed,
                "results": results,
                "screenshots": screenshots,
                "via": "bridge-chrome-cdp",
                "executed_on": "bridge",
            ]
        } catch {
            stop()
            return ["available": false, "passed": false, "executed_on": "bridge", "error": "browser_check Mac Chrome : \(error.localizedDescription)"]
        }
    }
}

// MARK: - Job Dispatcher (Parity with python bridge worker)

func executeJob(action: String, payload: [String: Any], rootDir: String, jobId: String = "") -> (Bool, [String: Any], String?) {
    try? FileManager.default.createDirectory(atPath: rootDir, withIntermediateDirectories: true)
    let fm = FileManager.default
    switch action {
    case "ping":
        return (true, [
            "ok": true,
            "pong": true,
            "device": Host.current().localizedName ?? ProcessInfo.processInfo.hostName,
            "os": "macOS",
            "version": APP_VERSION,
            "root": URL(fileURLWithPath: rootDir).lastPathComponent,
            "capabilities": detectLocalCapabilities(),
            "executed_on": "bridge",
        ], nil)

    case "list_files":
        return (true, ["files": listWorkspaceFiles(rootDir: rootDir), "executed_on": "bridge"], nil)

    case "create_dir":
        guard let rel = payload["path"] as? String else { return (false, ["executed_on": "bridge"], "Champ path manquant") }
        do {
            let url = try safePath(rootDir: rootDir, relPath: rel)
            try fm.createDirectory(at: url, withIntermediateDirectories: true)
            return (true, ["created": rel, "executed_on": "bridge"], nil)
        } catch {
            return (false, ["executed_on": "bridge"], error.localizedDescription)
        }

    case "read_file":
        guard let rel = payload["path"] as? String else { return (false, ["executed_on": "bridge"], "Champ path manquant") }
        do {
            let url = try safePath(rootDir: rootDir, relPath: rel)
            guard fm.fileExists(atPath: url.path) else {
                return (true, ["error": "fichier introuvable : \(rel)", "available_files": Array(listWorkspaceFiles(rootDir: rootDir).prefix(80)), "executed_on": "bridge"], nil)
            }
            let data = try Data(contentsOf: url)
            if data.count > 2 * 1024 * 1024 { return (false, ["executed_on": "bridge"], "Fichier trop volumineux (> 2 Mo)") }
            let text = String(data: data, encoding: .utf8) ?? ""
            if let offset = payload["offset"] as? Int {
                let off = max(0, offset)
                let slice = String(text.dropFirst(off).prefix(24000))
                var res: [String: Any] = ["path": rel, "content": slice, "executed_on": "bridge"]
                if text.count > off + 24000 { res["next_offset"] = off + 24000 }
                return (true, res, nil)
            }
            let lines = text.split(separator: "\n", omittingEmptySubsequences: false).map(String.init)
            let start = max(0, ((payload["start"] as? Int) ?? 1) - 1)
            let part = lines.dropFirst(start).prefix(120).joined(separator: "\n")
            return (true, [
                "path": rel,
                "start": start + 1,
                "total_lines": lines.count,
                "content": String(part.prefix(24000)),
                "truncated": part.count > 24000 || (start + 120 < lines.count),
                "executed_on": "bridge",
            ], nil)
        } catch {
            return (false, ["executed_on": "bridge"], error.localizedDescription)
        }

    case "search_code":
        guard let query = (payload["query"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines), !query.isEmpty else {
            return (false, ["executed_on": "bridge"], "Champ query requis")
        }
        let pathFilter = (payload["path"] as? String) ?? ""
        let useRegex = (payload["regex"] as? Bool) ?? false
        let maxRes = max(1, min(80, (payload["max_results"] as? Int) ?? 50))
        let regex: NSRegularExpression?
        do {
            regex = try NSRegularExpression(pattern: useRegex ? query : NSRegularExpression.escapedPattern(for: query), options: [.caseInsensitive])
        } catch {
            return (false, ["executed_on": "bridge"], "Regex invalide : \(error.localizedDescription)")
        }
        var matches: [[String: Any]] = []
        var truncated = false
        for rel in listWorkspaceFiles(rootDir: rootDir) {
            if !pathFilter.isEmpty && !(rel == pathFilter || rel.hasPrefix(pathFilter.trimmingCharacters(in: CharacterSet(charactersIn: "/")) + "/")) {
                continue
            }
            guard let url = try? safePath(rootDir: rootDir, relPath: rel),
                  let content = try? String(contentsOf: url, encoding: .utf8) else { continue }
            let lines = content.split(separator: "\n", omittingEmptySubsequences: false).map(String.init)
            for (idx, line) in lines.enumerated() {
                let ns = line as NSString
                if regex?.firstMatch(in: line, range: NSRange(location: 0, length: ns.length)) != nil {
                    matches.append(["path": rel, "line": idx + 1, "text": String(line.prefix(240))])
                    if matches.count >= maxRes {
                        truncated = true
                        break
                    }
                }
            }
            if truncated { break }
        }
        return (true, ["matches": matches, "truncated": truncated, "executed_on": "bridge"], nil)

    case "file_outline":
        guard let rel = payload["path"] as? String else { return (false, ["executed_on": "bridge"], "Champ path manquant") }
        do {
            let url = try safePath(rootDir: rootDir, relPath: rel)
            let text = try String(contentsOf: url, encoding: .utf8)
            let lines = text.split(separator: "\n", omittingEmptySubsequences: false).map(String.init)
            let ext = "." + url.pathExtension.lowercased()
            let pattern: String
            if ext == ".js" || ext == ".mjs" || ext == ".ts" {
                pattern = #"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?(?:function\s+\w+|class\s+\w+|(?:const|let|var)\s+\w+\s*=)"#
            } else if ext == ".css" {
                pattern = #"^\s*(?:@media|@keyframes|[.#][A-Za-z0-9_-][^{]*)"#
            } else if ext == ".html" {
                pattern = #"<(?:section|header|main|footer|nav|canvas|script|link|form|dialog)\b|id=[\"']"#
            } else if ext == ".py" {
                pattern = #"^\s*(?:async\s+)?(?:def|class)\s+\w+"#
            } else {
                pattern = #"^\s*#"#
            }
            let re = try? NSRegularExpression(pattern: pattern, options: [.caseInsensitive])
            var symbols: [[String: Any]] = []
            for (i, line) in lines.enumerated() {
                let ns = line as NSString
                if re?.firstMatch(in: line, range: NSRange(location: 0, length: ns.length)) != nil {
                    symbols.append(["line": i + 1, "symbol": String(line.trimmingCharacters(in: .whitespaces).prefix(140))])
                    if symbols.count >= 120 { break }
                }
            }
            return (true, ["path": rel, "total_lines": lines.count, "symbols": symbols, "truncated": symbols.count >= 120, "executed_on": "bridge"], nil)
        } catch {
            return (false, ["executed_on": "bridge"], error.localizedDescription)
        }

    case "write_file", "replace_text":
        guard let rel = payload["path"] as? String else { return (false, ["executed_on": "bridge"], "Champ path manquant") }
        do {
            let url = try safePath(rootDir: rootDir, relPath: rel)
            let before = (try? String(contentsOf: url, encoding: .utf8)) ?? ""
            let after: String
            if action == "write_file" {
                guard let content = payload["content"] as? String else { return (false, ["executed_on": "bridge"], "Champ content manquant") }
                if content.utf8.count > MAX_FILE_BYTES { return (false, ["executed_on": "bridge"], "Fichier trop volumineux (max 512 ko)") }
                after = content
            } else {
                let oldStr = (payload["old"] as? String) ?? ""
                let newStr = (payload["new"] as? String) ?? ""
                guard !oldStr.isEmpty else { return (true, ["error": "ancien texte vide", "executed_on": "bridge"], nil) }
                let parts = before.components(separatedBy: oldStr)
                let cnt = parts.count - 1
                if cnt != 1 {
                    let msg = cnt == 0 ? "ancien texte absent : relis le fichier" : "ancien texte non unique (\(cnt) occurrences)"
                    return (true, ["error": msg, "executed_on": "bridge"], nil)
                }
                after = before.replacingOccurrences(of: oldStr, with: newStr)
            }
            if before.utf8.count >= 400 && before != after {
                _ = createCheckpoint(rootDir: rootDir, label: "avant modification de \(rel)", auto: true)
            }
            try fm.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            try Data(after.utf8).write(to: url, options: .atomic)
            let d = computeLineDiff(before: before, after: after, path: rel)
            return (true, ["saved": rel, "bytes": after.utf8.count, "added": d.added, "removed": d.removed, "diff": d.diff, "executed_on": "bridge"], nil)
        } catch {
            return (false, ["executed_on": "bridge"], error.localizedDescription)
        }

    case "delete_file":
        guard let rel = payload["path"] as? String else { return (false, ["executed_on": "bridge"], "Champ path manquant") }
        do {
            let url = try safePath(rootDir: rootDir, relPath: rel)
            guard fm.fileExists(atPath: url.path) else {
                return (true, ["error": "fichier introuvable : \(rel)", "executed_on": "bridge"], nil)
            }
            _ = createCheckpoint(rootDir: rootDir, label: "avant suppression de \(rel)", auto: true)
            try fm.removeItem(at: url)
            return (true, ["deleted": rel, "executed_on": "bridge"], nil)
        } catch {
            return (false, ["executed_on": "bridge"], error.localizedDescription)
        }

    case "create_checkpoint":
        let lbl = (payload["label"] as? String) ?? "point manuel"
        let cp = createCheckpoint(rootDir: rootDir, label: lbl, auto: false)
        return (true, ["checkpoint": cp, "executed_on": "bridge"], nil)

    case "list_checkpoints":
        return (true, ["checkpoints": loadCheckpointIndex(rootDir: rootDir), "executed_on": "bridge"], nil)

    case "restore_checkpoint":
        let cpId = (payload["checkpoint_id"] as? String) ?? ""
        do {
            return (true, try restoreCheckpoint(rootDir: rootDir, cpId: cpId), nil)
        } catch {
            return (false, ["executed_on": "bridge"], error.localizedDescription)
        }

    case "run_command":
        return runSandboxedCommand(rootDir: rootDir, payload: payload, jobId: jobId)

    case "local_server_start":
        return LocalDevServerManager.shared.start(rootDir: rootDir, payload: payload)

    case "local_server_status", "local_server_logs":
        return (true, LocalDevServerManager.shared.status(), nil)

    case "local_server_stop":
        return (true, LocalDevServerManager.shared.stop(), nil)

    case "browser_action":
        return LocalChromeCDP.shared.execute(payload)

    case "browser_check":
        return (true, LocalChromeCDP.shared.runBrowserCheck(rootDir: rootDir, payload: payload), nil)

    default:
        return (false, ["unsupported": true, "executed_on": "bridge"], "Action '\(action)' non prise en charge par cette version de Mia Bridge.")
    }
}

// MARK: - Background Worker Engine

final class AtomicFlag: @unchecked Sendable {
    private let lock = NSLock()
    private var value = false
    func set() { lock.lock(); value = true; lock.unlock() }
    func get() -> Bool { lock.lock(); defer { lock.unlock() }; return value }
}

class BridgeWorker {
    var config: BridgeConfig
    var onStatusChange: ((String, Bool, String) -> Void)?
    private var running = false
    private let queue = DispatchQueue(label: "local.mia.bridge.worker")
    var lastPermissions: [String: Any] = [:]

    init(config: BridgeConfig) {
        self.config = config
        LocalChromeCDP.shared.visibleMode = config.browserVisible ?? false
    }

    func start() {
        guard !running else { return }
        running = true
        queue.async { [weak self] in self?.loop() }
    }

    func stop() {
        running = false
    }

    func sendHello() -> Bool {
        let deviceName = Host.current().localizedName ?? ProcessInfo.processInfo.hostName
        let rootLabel = URL(fileURLWithPath: config.rootDir).lastPathComponent
        let bodyDict: [String: Any] = [
            "device_name": deviceName,
            "os_name": "macOS \(ProcessInfo.processInfo.operatingSystemVersionString)",
            "root_label": rootLabel,
            "capabilities": detectLocalCapabilities(),
        ]
        guard let body = try? JSONSerialization.data(withJSONObject: bodyDict) else { return false }
        let (status, data, _) = signedRequest(cfg: config, method: "POST", path: "/api/agent/bridge/worker/hello", body: body)
        if status == 200, let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
            if let perms = json["permissions"] as? [String: Any] {
                lastPermissions = perms
            }
            if let vis = json["browser_visible"] as? Bool {
                LocalChromeCDP.shared.visibleMode = vis
            }
            return true
        }
        return status == 200
    }

    func checkCancellations() {
        guard !RunningProcesses.shared.activeJobIds().isEmpty else { return }
        let (st, data, _) = signedRequest(cfg: config, method: "POST", path: "/api/agent/bridge/worker/cancelled", body: Data())
        if st == 200, let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
           let ids = json["cancelled"] as? [String], !ids.isEmpty {
            RunningProcesses.shared.cancel(ids: ids)
        }
    }

    func pollOnce() -> (connected: Bool, revoked: Bool, handledJob: Bool) {
        let (status, data, err) = signedRequest(cfg: config, method: "POST", path: "/api/agent/bridge/worker/next", body: Data())
        if err != nil { return (false, false, false) }
        if status == 401 || status == 403 { return (false, true, false) }
        if status != 200 { return (false, false, false) }
        guard let job = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let id = job["id"] as? String,
              let action = job["action"] as? String else {
            return (true, false, false)
        }
        let payload = (job["payload"] as? [String: Any]) ?? [:]
        let cfgRef = config
        let stopPoll = AtomicFlag()
        DispatchQueue.global().async {
            while !stopPoll.get() {
                Thread.sleep(forTimeInterval: 0.6)
                if stopPoll.get() { break }
                let (st, d, _) = signedRequest(cfg: cfgRef, method: "POST", path: "/api/agent/bridge/worker/cancelled", body: Data())
                if st == 200, let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
                   let ids = j["cancelled"] as? [String], ids.contains(id) {
                    RunningProcesses.shared.cancel(ids: [id])
                    break
                }
            }
        }
        let (ok, result, errMsg) = executeJob(action: action, payload: payload, rootDir: config.rootDir, jobId: id)
        stopPoll.set()
        if ok {
            let body = (try? JSONSerialization.data(withJSONObject: result)) ?? Data("{}".utf8)
            _ = signedRequest(cfg: config, method: "POST", path: "/api/agent/bridge/worker/\(id)/result", body: body)
        } else {
            var errObj: [String: Any] = ["error": errMsg ?? "Erreur locale"]
            if let unsup = result["unsupported"] as? Bool, unsup { errObj["unsupported"] = true }
            let body = (try? JSONSerialization.data(withJSONObject: errObj)) ?? Data("{}".utf8)
            _ = signedRequest(cfg: config, method: "POST", path: "/api/agent/bridge/worker/\(id)/failure", body: body)
        }
        return (true, false, true)
    }

    private func loop() {
        var backoff: TimeInterval = 2.0
        var helloDone = false
        while running {
            if !helloDone {
                if sendHello() {
                    helloDone = true
                    backoff = 2.0
                    DispatchQueue.main.async { self.onStatusChange?("Connecté à Mia", true, "") }
                } else {
                    DispatchQueue.main.async { self.onStatusChange?("Reconnexion en cours…", false, "Serveur Mia injoignable") }
                    Thread.sleep(forTimeInterval: backoff)
                    backoff = min(backoff * 1.5, 10.0)
                    continue
                }
            }
            let (connected, revoked, handled) = pollOnce()
            if revoked {
                DispatchQueue.main.async { self.onStatusChange?("Appairage révoqué", false, "Ré-appaire depuis les Réglages de Mia.") }
                running = false
                return
            }
            if !connected {
                helloDone = false
                DispatchQueue.main.async { self.onStatusChange?("Reconnexion automatique…", false, "Connexion réseau interrompue") }
                Thread.sleep(forTimeInterval: backoff)
                backoff = min(backoff * 1.5, 10.0)
                continue
            }
            backoff = 2.0
            if !handled { Thread.sleep(forTimeInterval: 1.5) }
        }
    }
}

// MARK: - LaunchAgent (Auto-start at Login)

func isAutoStartEnabled() -> Bool {
    FileManager.default.fileExists(atPath: LAUNCH_AGENT_PLIST.path)
}

func setAutoStart(_ enabled: Bool) {
    let fm = FileManager.default
    if !enabled {
        try? fm.removeItem(at: LAUNCH_AGENT_PLIST)
        return
    }
    let execPath = Bundle.main.executablePath ?? ProcessInfo.processInfo.arguments[0]
    let plist: [String: Any] = [
        "Label": "local.mia.bridge",
        "ProgramArguments": [execPath],
        "RunAtLoad": true,
        "KeepAlive": false,
    ]
    try? fm.createDirectory(at: LAUNCH_AGENT_PLIST.deletingLastPathComponent(), withIntermediateDirectories: true)
    if let data = try? PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0) {
        try? data.write(to: LAUNCH_AGENT_PLIST, options: .atomic)
    }
}

// MARK: - Self-Audit Harness (Real Mac End-to-End Verification)

func runSelfAudit(rootDir: String) -> [String: Any] {
    let fm = FileManager.default
    let rootURL = URL(fileURLWithPath: rootDir).standardizedFileURL
    let base = fm.temporaryDirectory.appendingPathComponent("mia-audit-\(UUID().uuidString.prefix(8))", isDirectory: true)
    try? fm.removeItem(at: rootURL)
    try? fm.createDirectory(at: rootURL, withIntermediateDirectories: true)
    try? fm.createDirectory(at: base, withIntermediateDirectories: true)
    let outsideFile = base.appendingPathComponent("outside_secret.txt")
    try? Data("TOP_SECRET_OUTSIDE".utf8).write(to: outsideFile)
    defer { try? fm.removeItem(at: base) }

    var checks: [[String: Any]] = []
    func rec(_ name: String, _ pass: Bool, _ detail: String = "") {
        checks.append(["name": name, "pass": pass, "detail": detail])
    }

    // 1) create_dir + write_file + read_file + replace_text
    let (dOK, _, _) = executeJob(action: "create_dir", payload: ["path": "src"], rootDir: rootDir)
    let (wOK, wRes, _) = executeJob(action: "write_file", payload: ["path": "src/app.js", "content": String(repeating: "// hdr\n", count: 90) + "const x = 'v1';\n"], rootDir: rootDir)
    let (rOK, rRes, _) = executeJob(action: "read_file", payload: ["path": "src/app.js"], rootDir: rootDir)
    let (rpOK, rpRes, _) = executeJob(action: "replace_text", payload: ["path": "src/app.js", "old": "const x = 'v1';", "new": "const x = 'v2';"], rootDir: rootDir)
    rec("files_mkdir_write_read_replace", dOK && wOK && rOK && rpOK && ((rRes["content"] as? String)?.contains("v1") == true) && ((rpRes["added"] as? Int) ?? 0) >= 1, "\(wRes["bytes"] ?? 0) bytes")

    // 2) Checkpoints & restore
    let (_, cpRes, _) = executeJob(action: "create_checkpoint", payload: ["label": "audit-v2"], rootDir: rootDir)
    let cpId = ((cpRes["checkpoint"] as? [String: Any])?["id"] as? String) ?? ""
    _ = executeJob(action: "replace_text", payload: ["path": "src/app.js", "old": "const x = 'v2';", "new": "const x = 'v3';"], rootDir: rootDir)
    let (_, lstRes, _) = executeJob(action: "list_checkpoints", payload: [:], rootDir: rootDir)
    let (rstOK, _, _) = executeJob(action: "restore_checkpoint", payload: ["checkpoint_id": cpId], rootDir: rootDir)
    let (_, rAfter, _) = executeJob(action: "read_file", payload: ["path": "src/app.js"], rootDir: rootDir)
    rec("checkpoints_diff_restore", !cpId.isEmpty && rstOK && (((lstRes["checkpoints"] as? [[String: Any]])?.count ?? 0) >= 1) && ((rAfter["content"] as? String)?.contains("v2") == true), "cp=\(cpId)")

    // 3) Symlink, nested symlink, path traversal & .env confinement
    try? fm.createSymbolicLink(atPath: "\(rootDir)/escape_link.txt", withDestinationPath: outsideFile.path)
    try? fm.createSymbolicLink(atPath: "\(rootDir)/escape_dir", withDestinationPath: base.path)
    let (travOK, _, _) = executeJob(action: "read_file", payload: ["path": "../outside_secret.txt"], rootDir: rootDir)
    let (symOK, _, _) = executeJob(action: "read_file", payload: ["path": "escape_link.txt"], rootDir: rootDir)
    let (nestSymOK, _, _) = executeJob(action: "write_file", payload: ["path": "escape_dir/sub/pwn.txt", "content": "x"], rootDir: rootDir)
    let (envOK, _, _) = executeJob(action: "write_file", payload: ["path": ".env", "content": "SECRET=1"], rootDir: rootDir)
    rec("path_symlink_env_isolation", !travOK && !symOK && !nestSymOK && !envOK, "trav=\(travOK) sym=\(symOK) nestSym=\(nestSymOK) env=\(envOK)")

    // 4) Python, Node, Git, npm & command cancellation inside sandbox
    let (_, pyRes, _) = executeJob(action: "run_command", payload: ["command": "python3 -c \"print('py-ok')\""], rootDir: rootDir)
    let (_, ndRes, _) = executeJob(action: "run_command", payload: ["command": "node --check src/app.js"], rootDir: rootDir)
    let (_, gitRes, _) = executeJob(action: "run_command", payload: ["command": "git init -q"], rootDir: rootDir)
    _ = executeJob(action: "write_file", payload: ["path": "package.json", "content": "{\"name\":\"audit-app\",\"version\":\"1.0.0\",\"scripts\":{\"build\":\"node -e \\\"console.log('built-ok')\\\"\"}}"], rootDir: rootDir)
    let (_, npmRes, _) = executeJob(action: "run_command", payload: ["command": "npm run build"], rootDir: rootDir)
    let cancelJobId = "audit-cancel-job"
    DispatchQueue.global().asyncAfter(deadline: .now() + 0.4) {
        RunningProcesses.shared.cancel(ids: [cancelJobId])
    }
    let tCancel0 = Date()
    let (_, cancelRes, _) = executeJob(action: "run_command", payload: ["command": "python3 -c \"import time; time.sleep(10)\""], rootDir: rootDir, jobId: cancelJobId)
    let cancelElapsed = Date().timeIntervalSince(tCancel0)
    rec("python_node_git_npm_commands", (pyRes["ok"] as? Bool) == true && (ndRes["ok"] as? Bool) == true && (gitRes["ok"] as? Bool) == true && (npmRes["ok"] as? Bool) == true, "py=\(pyRes["exit_code"] ?? -1) nd=\(ndRes["exit_code"] ?? -1) git=\(gitRes["exit_code"] ?? -1) npm=\(npmRes["exit_code"] ?? -1)")
    rec("command_stop_cancel", (cancelRes["ok"] as? Bool) == false && cancelElapsed < 4.0, String(format: "elapsed=%.2fs exit=%d", cancelElapsed, (cancelRes["exit_code"] as? Int) ?? -1))

    // 5) Seatbelt command escape prevention (must FAIL reading ~/.ssh or ~/.config/mia-bridge/config.json or writing /tmp/outside)
    let home = fm.homeDirectoryForCurrentUser.path
    let (_, esc1, _) = executeJob(action: "run_command", payload: ["command": "python3 -c \"open('\(home)/.config/mia-bridge/config.json')\""], rootDir: rootDir)
    let (_, esc2, _) = executeJob(action: "run_command", payload: ["command": "python3 -c \"open('/tmp/mia_escape_test','w').write('x')\""], rootDir: rootDir)
    rec("seatbelt_escape_blocked", (esc1["ok"] as? Bool) == false && (esc2["ok"] as? Bool) == false, "cfgExit=\(esc1["exit_code"] ?? -1) tmpExit=\(esc2["exit_code"] ?? -1)")

    // 6) local_server + browser_check + visible toggle + delete_file
    _ = executeJob(action: "write_file", payload: ["path": "index.html", "content": "<!doctype html><html><body><h1 id='h'>Audit OK</h1><button id='b' onclick=\"document.getElementById('h').textContent='Clicked'\">Go</button></body></html>"], rootDir: rootDir)
    let (srvOK, srvRes, _) = executeJob(action: "local_server_start", payload: ["port": 4199], rootDir: rootDir)
    let (chkOK, chkRes, _) = executeJob(action: "browser_check", payload: ["use_root": true, "viewports": ["ordinateur"], "steps": [["action": "click", "selector": "#b", "name": "clic"], ["action": "expect_text", "selector": "#h", "value": "Clicked", "name": "vérif"]]], rootDir: rootDir)
    let (srvStopOK, _, _) = executeJob(action: "local_server_stop", payload: [:], rootDir: rootDir)
    _ = LocalChromeCDP.shared.execute(["action": "close"])
    let (delOK, _, _) = executeJob(action: "delete_file", payload: ["path": "index.html"], rootDir: rootDir)
    let (unsupOK, unsupRes, _) = executeJob(action: "unknown_future_op", payload: [:], rootDir: rootDir)
    rec("local_server_browser_check", srvOK && (srvRes["ready"] as? Bool) == true && chkOK && (chkRes["passed"] as? Bool) == true && srvStopOK, "via=\(chkRes["via"] ?? "")")
    rec("delete_and_explicit_unsupported", delOK && !unsupOK && (unsupRes["unsupported"] as? Bool) == true, "")

    let allPass = checks.allSatisfy { ($0["pass"] as? Bool) == true }
    return ["passed": allPass, "checks": checks, "version": APP_VERSION, "capabilities": detectLocalCapabilities()]
}

// MARK: - Native AppKit GUI

class AppDelegate: NSObject, NSApplicationDelegate {
    var window: NSWindow!
    var statusDot: NSTextField!
    var statusLabel: NSTextField!
    var subLabel: NSTextField!
    var serverField: NSTextField!
    var codeField: NSTextField!
    var pairButton: NSButton!
    var folderLabel: NSTextField!
    var permsLabel: NSTextField!
    var visibleCheck: NSButton!
    var autoStartCheck: NSButton!
    var diagView: NSTextView!
    var worker: BridgeWorker?
    var config: BridgeConfig?

    func applicationDidFinishLaunching(_ notification: Notification) {
        config = loadConfig()
        buildUI()
        NSAppleEventManager.shared().setEventHandler(
            self,
            andSelector: #selector(handleGetURL(event:withReplyEvent:)),
            forEventClass: AEEventClass(kInternetEventClass),
            andEventID: AEEventID(kAEGetURL)
        )
        if let cfg = config {
            serverField.stringValue = cfg.serverURL
            folderLabel.stringValue = cfg.rootDir
            visibleCheck.state = (cfg.browserVisible ?? false) ? .on : .off
            startWorker(cfg)
        } else {
            folderLabel.stringValue = DEFAULT_ROOT.path
            try? FileManager.default.createDirectory(at: DEFAULT_ROOT, withIntermediateDirectories: true)
            detectServerAsync()
        }
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationWillTerminate(_ notification: Notification) {
        worker?.stop()
        _ = LocalDevServerManager.shared.stop()
        LocalChromeCDP.shared.stop()
    }

    @objc func handleGetURL(event: NSAppleEventDescriptor, withReplyEvent replyEvent: NSAppleEventDescriptor) {
        guard let urlStr = event.paramDescriptor(forKeyword: AEKeyword(keyDirectObject))?.stringValue,
              let comps = URLComponents(string: urlStr) else { return }
        let items = comps.queryItems ?? []
        if let server = items.first(where: { $0.name == "server" })?.value, !server.isEmpty {
            serverField.stringValue = server
        }
        if let code = items.first(where: { $0.name == "code" })?.value, !code.isEmpty {
            codeField.stringValue = code
            pairAction()
        }
    }

    func buildUI() {
        window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 470, height: 600),
            styleMask: [.titled, .closable, .miniaturizable],
            backing: .buffered,
            defer: false
        )
        window.center()
        window.title = "Mia.bridge v\(APP_VERSION)"
        let v = NSView(frame: window.contentView!.bounds)
        window.contentView = v

        let title = makeLabel("Mia.bridge", size: 20, bold: true, frame: NSRect(x: 20, y: 555, width: 240, height: 28))
        v.addSubview(title)

        statusDot = makeLabel("●", size: 16, bold: true, frame: NSRect(x: 20, y: 526, width: 20, height: 22))
        statusDot.textColor = .systemOrange
        v.addSubview(statusDot)

        statusLabel = makeLabel("Recherche de Mia sur le réseau local…", size: 13, bold: true, frame: NSRect(x: 42, y: 527, width: 408, height: 20))
        v.addSubview(statusLabel)

        subLabel = makeLabel("Aucune installation Python ni terminal requis.", size: 11, bold: false, frame: NSRect(x: 42, y: 508, width: 408, height: 18))
        subLabel.textColor = .secondaryLabelColor
        v.addSubview(subLabel)

        v.addSubview(makeLabel("Serveur Mia :", size: 12, bold: true, frame: NSRect(x: 20, y: 472, width: 100, height: 18)))
        serverField = NSTextField(frame: NSRect(x: 120, y: 469, width: 250, height: 24))
        serverField.placeholderString = "http://mia.local:3000"
        v.addSubview(serverField)

        let detectBtn = NSButton(title: "Détecter", target: self, action: #selector(detectServerAsync))
        detectBtn.frame = NSRect(x: 376, y: 467, width: 74, height: 28)
        v.addSubview(detectBtn)

        v.addSubview(makeLabel("Code (6 car.) :", size: 12, bold: true, frame: NSRect(x: 20, y: 434, width: 100, height: 18)))
        codeField = NSTextField(frame: NSRect(x: 120, y: 431, width: 150, height: 24))
        codeField.placeholderString = "ABC-123"
        v.addSubview(codeField)

        pairButton = NSButton(title: "Appairer", target: self, action: #selector(pairAction))
        pairButton.bezelStyle = .rounded
        pairButton.frame = NSRect(x: 278, y: 429, width: 92, height: 28)
        v.addSubview(pairButton)

        let unpairBtn = NSButton(title: "Délier", target: self, action: #selector(unpairAction))
        unpairBtn.frame = NSRect(x: 376, y: 429, width: 74, height: 28)
        v.addSubview(unpairBtn)

        v.addSubview(makeLabel("Dossier autorisé (isolé) :", size: 12, bold: true, frame: NSRect(x: 20, y: 390, width: 200, height: 18)))
        folderLabel = makeLabel(DEFAULT_ROOT.path, size: 11, bold: false, frame: NSRect(x: 20, y: 370, width: 346, height: 18))
        folderLabel.textColor = .secondaryLabelColor
        v.addSubview(folderLabel)

        let folderBtn = NSButton(title: "Choisir…", target: self, action: #selector(pickFolder))
        folderBtn.frame = NSRect(x: 372, y: 366, width: 78, height: 26)
        v.addSubview(folderBtn)

        permsLabel = makeLabel("Permissions : en attente d'appairage\nCapacités : fichiers isolés, Seatbelt sandbox, checkpoints, serveur local, Chrome", size: 11, bold: false, frame: NSRect(x: 20, y: 314, width: 430, height: 42))
        permsLabel.maximumNumberOfLines = 3
        v.addSubview(permsLabel)

        visibleCheck = NSButton(checkboxWithTitle: "Fenêtre Chrome visible (profil Mia dédié — connexion manuelle)", target: self, action: #selector(toggleVisibleBrowser))
        visibleCheck.frame = NSRect(x: 20, y: 282, width: 430, height: 22)
        v.addSubview(visibleCheck)

        autoStartCheck = NSButton(checkboxWithTitle: "Démarrer automatiquement à l'ouverture de session macOS", target: self, action: #selector(toggleAutoStart))
        autoStartCheck.frame = NSRect(x: 20, y: 254, width: 430, height: 22)
        autoStartCheck.state = isAutoStartEnabled() ? .on : .off
        v.addSubview(autoStartCheck)

        let diagBtn = NSButton(title: "Diagnostic", target: self, action: #selector(runDiagnostics))
        diagBtn.frame = NSRect(x: 20, y: 214, width: 96, height: 28)
        v.addSubview(diagBtn)

        let chromeBtn = NSButton(title: "Ouvrir Chrome", target: self, action: #selector(openVisibleChrome))
        chromeBtn.frame = NSRect(x: 122, y: 214, width: 112, height: 28)
        v.addSubview(chromeBtn)

        let updateBtn = NSButton(title: "MàJ", target: self, action: #selector(openUpdate))
        updateBtn.frame = NSRect(x: 240, y: 214, width: 62, height: 28)
        v.addSubview(updateBtn)

        let uninstallBtn = NSButton(title: "Désinstaller", target: self, action: #selector(uninstallAction))
        uninstallBtn.frame = NSRect(x: 308, y: 214, width: 142, height: 28)
        v.addSubview(uninstallBtn)

        let scroll = NSScrollView(frame: NSRect(x: 20, y: 20, width: 430, height: 182))
        scroll.hasVerticalScroller = true
        scroll.borderType = .bezelBorder
        diagView = NSTextView(frame: scroll.bounds)
        diagView.isEditable = false
        diagView.font = NSFont.monospacedSystemFont(ofSize: 11, weight: .regular)
        diagView.string = "Prêt (v\(APP_VERSION)). Ouvre Mia → Réglages → Mia.bridge pour générer un code à 6 caractères.\n"
        scroll.documentView = diagView
        v.addSubview(scroll)

        window.makeKeyAndOrderFront(nil)
    }

    func makeLabel(_ text: String, size: CGFloat, bold: Bool, frame: NSRect) -> NSTextField {
        let lbl = NSTextField(labelWithString: text)
        lbl.frame = frame
        lbl.font = bold ? NSFont.boldSystemFont(ofSize: size) : NSFont.systemFont(ofSize: size)
        return lbl
    }

    func log(_ msg: String) {
        DispatchQueue.main.async {
            self.diagView.string += msg + "\n"
            self.diagView.scrollToEndOfDocument(nil)
        }
    }

    @objc func toggleVisibleBrowser() {
        let vis = (visibleCheck.state == .on)
        LocalChromeCDP.shared.visibleMode = vis
        if var cfg = config {
            cfg.browserVisible = vis
            try? saveConfig(cfg)
            config = cfg
        }
        DispatchQueue.global().async {
            _ = LocalChromeCDP.shared.execute(["action": "set_mode", "visible": vis])
        }
        log(vis ? "✓ Mode Chrome visible activé (profil Mia)." : "✓ Mode Chrome headless activé.")
    }

    @objc func openVisibleChrome() {
        visibleCheck.state = .on
        LocalChromeCDP.shared.visibleMode = true
        DispatchQueue.global().async {
            _ = LocalChromeCDP.shared.execute(["action": "set_mode", "visible": true, "focus": true])
        }
        log("ℹ Fenêtre Chrome Mia ouverte au premier plan.")
    }

    @objc func detectServerAsync() {
        statusLabel.stringValue = "Recherche de Mia sur le réseau local…"
        DispatchQueue.global().async {
            if let found = discoverLANServer() {
                DispatchQueue.main.async {
                    if self.serverField.stringValue.isEmpty { self.serverField.stringValue = found }
                    if self.config == nil {
                        self.statusLabel.stringValue = "Serveur Mia détecté (\(found))"
                        self.subLabel.stringValue = "Entre le code à 6 caractères affiché dans Mia."
                    }
                    self.log("✓ Serveur Mia détecté automatiquement : \(found)")
                }
            } else {
                DispatchQueue.main.async {
                    if self.config == nil {
                        self.statusLabel.stringValue = "Serveur non détecté automatiquement"
                        self.subLabel.stringValue = "Saisis l'adresse de Mia (ex. http://192.168.1.42:3000)."
                    }
                    self.log("ℹ Aucun serveur Mia trouvé sur mia.local / localhost.")
                }
            }
        }
    }

    @objc func pairAction() {
        let server = serverField.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        let code = codeField.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        if server.isEmpty || code.isEmpty {
            log("⚠ Indique l'adresse du serveur et le code à 6 caractères.")
            return
        }
        pairButton.isEnabled = false
        statusLabel.stringValue = "Appairage en cours…"
        let rootDir = folderLabel.stringValue
        DispatchQueue.global().async {
            let (cfg, err) = exchangeCode(serverURL: server, code: code, rootDir: rootDir)
            DispatchQueue.main.async {
                self.pairButton.isEnabled = true
                if let err = err {
                    self.statusDot.textColor = .systemRed
                    self.statusLabel.stringValue = "Échec de l'appairage"
                    self.subLabel.stringValue = err
                    self.log("✗ Appairage échoué : \(err)")
                    return
                }
                if var cfg = cfg {
                    cfg.browserVisible = (self.visibleCheck.state == .on)
                    do {
                        try saveConfig(cfg)
                        self.config = cfg
                        self.codeField.stringValue = ""
                        self.log("✓ Appairé avec succès pour \(cfg.userName) !")
                        self.startWorker(cfg)
                    } catch {
                        self.log("✗ Impossible d'enregistrer la configuration : \(error.localizedDescription)")
                    }
                }
            }
        }
    }

    func startWorker(_ cfg: BridgeConfig) {
        worker?.stop()
        let w = BridgeWorker(config: cfg)
        w.onStatusChange = { [weak self] title, online, detail in
            guard let self = self else { return }
            self.statusDot.textColor = online ? .systemGreen : .systemOrange
            self.statusLabel.stringValue = online ? "Connecté (\(cfg.userName.isEmpty ? cfg.serverURL : cfg.userName))" : title
            self.subLabel.stringValue = detail.isEmpty ? cfg.serverURL : detail
            if online {
                let p = w.lastPermissions
                let wr = (p["allow_write"] as? String) ?? "auto"
                let ex = (p["allow_exec"] as? String) ?? "ask"
                let dl = (p["allow_delete"] as? String) ?? "ask"
                self.permsLabel.stringValue = "Permissions : écriture=\(wr) · commandes=\(ex) · suppression=\(dl)\nCapacités : Seatbelt sandbox, checkpoints, serveur local, Chrome"
            }
        }
        worker = w
        w.start()
    }

    @objc func pickFolder() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.canCreateDirectories = true
        if panel.runModal() == .OK, let url = panel.url {
            folderLabel.stringValue = url.path
            if var cfg = config {
                cfg.rootDir = url.path
                try? saveConfig(cfg)
                config = cfg
                startWorker(cfg)
            }
            log("✓ Dossier autorisé mis à jour : \(url.path)")
        }
    }

    @objc func toggleAutoStart() {
        setAutoStart(autoStartCheck.state == .on)
        log(autoStartCheck.state == .on ? "✓ Démarrage automatique activé." : "✓ Démarrage automatique désactivé.")
    }

    @objc func runDiagnostics() {
        log("— Diagnostic en cours —")
        let server = serverField.stringValue.isEmpty ? (config?.serverURL ?? "") : serverField.stringValue
        let rootDir = folderLabel.stringValue
        DispatchQueue.global().async {
            let (ok, ver) = probeServer(server, timeout: 3.0)
            let writable = FileManager.default.isWritableFile(atPath: rootDir)
            let hasSandbox = FileManager.default.isExecutableFile(atPath: "/usr/bin/sandbox-exec")
            let chrome = findLocalChromium() != nil
            var authMsg = "Non appairé"
            if let cfg = self.config {
                let (st, _, err) = signedRequest(cfg: cfg, method: "GET", path: "/api/agent/bridge/worker/info")
                authMsg = err != nil ? "Erreur réseau (\(err!.localizedDescription))" : (st == 200 ? "Authentification HMAC valide" : "Refusé (HTTP \(st))")
            }
            self.log("• Serveur Mia (\(server)) : \(ok ? "OK (v\(ver))" : "INJOIGNABLE")")
            self.log("• Authentification : \(authMsg)")
            self.log("• Dossier local (\(rootDir)) : \(writable ? "OK" : "Inaccessible")")
            self.log("• Sandbox Seatbelt : \(hasSandbox ? "OK" : "Indisponible") · Chrome : \(chrome ? "OK" : "Absent")")
        }
    }

    @objc func openUpdate() {
        let base = (config?.serverURL ?? serverField.stringValue).trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        if let url = URL(string: base + "/api/agent/bridge/download/macos") {
            NSWorkspace.shared.open(url)
            log("ℹ Téléchargement de la dernière version lancé dans le navigateur.")
        }
    }

    @objc func unpairAction() {
        worker?.stop()
        worker = nil
        config = nil
        deleteConfig()
        statusDot.textColor = .systemOrange
        statusLabel.stringValue = "Non appairé"
        subLabel.stringValue = "Entre un nouveau code à 6 caractères depuis Mia."
        log("✓ Appairage local supprimé.")
    }

    @objc func uninstallAction() {
        let alert = NSAlert()
        alert.messageText = "Désinstaller Mia.bridge ?"
        alert.informativeText = "Cela supprime la configuration locale (~/.config/mia-bridge) et le démarrage automatique. Tes fichiers dans le dossier autorisé restent intacts."
        alert.addButton(withTitle: "Désinstaller")
        alert.addButton(withTitle: "Annuler")
        if alert.runModal() == .alertFirstButtonReturn {
            worker?.stop()
            _ = LocalDevServerManager.shared.stop()
            LocalChromeCDP.shared.stop()
            setAutoStart(false)
            deleteConfig()
            NSApp.terminate(nil)
        }
    }
}

// MARK: - Entry Point (GUI + CLI verification modes)

let args = ProcessInfo.processInfo.arguments
func argVal(_ flag: String) -> String? {
    guard let i = args.firstIndex(of: flag), i + 1 < args.count else { return nil }
    return args[i + 1]
}

if args.contains("--self-audit") {
    let rootDir = argVal("--root") ?? FileManager.default.temporaryDirectory.appendingPathComponent("mia-audit-root").path
    let report = runSelfAudit(rootDir: rootDir)
    let data = try! JSONSerialization.data(withJSONObject: report, options: [.prettyPrinted])
    print(String(data: data, encoding: .utf8)!)
    exit(((report["passed"] as? Bool) == true) ? 0 : 1)
} else if args.contains("--test-browser") {
    let urls = (argVal("--urls") ?? "https://example.com").split(separator: ",").map(String.init)
    LocalChromeCDP.shared.visibleMode = args.contains("--visible")
    var report: [[String: Any]] = []
    for u in urls {
        let t0 = Date()
        let (ok, res, err) = LocalChromeCDP.shared.execute(["action": "open", "url": u])
        let snap = (res["snapshot"] as? [String: Any]) ?? [:]
        report.append([
            "url": u,
            "ok": ok,
            "duration_s": round(Date().timeIntervalSince(t0) * 100) / 100,
            "http_status": snap["http_status"] as Any,
            "title": snap["title"] as Any,
            "visible": snap["visible"] as Any,
            "elements": (snap["elements"] as? [[String: Any]])?.count ?? 0,
            "has_screenshot": snap["has_screenshot"] as? Bool ?? false,
            "error": err ?? "",
        ])
    }
    _ = LocalChromeCDP.shared.execute(["action": "close"])
    let json = try! JSONSerialization.data(withJSONObject: report, options: [.prettyPrinted])
    print(String(data: json, encoding: .utf8)!)
    exit(0)
} else if args.contains("--worker-run") || args.contains("--test-pair") {
    let server = argVal("--server") ?? "http://127.0.0.1:3002"
    let code = argVal("--code") ?? ""
    let rootDir = argVal("--root") ?? DEFAULT_ROOT.path
    let maxJobs = Int(argVal("--max-jobs") ?? "0") ?? 0
    let timeoutS = TimeInterval(Int(argVal("--timeout") ?? "60") ?? 60)
    try? FileManager.default.createDirectory(atPath: rootDir, withIntermediateDirectories: true)
    let (cfg, err) = exchangeCode(serverURL: server, code: code, rootDir: rootDir)
    guard let cfg = cfg else {
        fputs("PAIR_ERROR: \(err ?? "unknown")\n", stderr)
        exit(1)
    }
    let w = BridgeWorker(config: cfg)
    guard w.sendHello() else {
        fputs("HELLO_ERROR\n", stderr)
        exit(2)
    }
    print("PAIRED_OK user=\(cfg.userName) root=\(rootDir)")
    fflush(stdout)
    var handledCount = 0
    let deadline = Date().addingTimeInterval(timeoutS)
    while Date() < deadline {
        let (connected, revoked, handled) = w.pollOnce()
        if revoked { fputs("REVOKED\n", stderr); break }
        if connected && handled {
            handledCount += 1
            if maxJobs > 0 && handledCount >= maxJobs {
                print("JOB_HANDLED_OK count=\(handledCount)")
                fflush(stdout)
                break
            }
        } else {
            Thread.sleep(forTimeInterval: 0.35)
        }
    }
    _ = LocalDevServerManager.shared.stop()
    LocalChromeCDP.shared.stop()
    if maxJobs > 0 && handledCount < maxJobs {
        fputs("TIMEOUT_WAITING_JOB\n", stderr)
        exit(4)
    }
    exit(0)
} else {
    let app = NSApplication.shared
    app.setActivationPolicy(.regular)
    let delegate = AppDelegate()
    app.delegate = delegate
    app.run()
}
