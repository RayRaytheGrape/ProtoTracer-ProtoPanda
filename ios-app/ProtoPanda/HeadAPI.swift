import Foundation

/// Talks to the Pi's HTTP API. Same rules as the web page: one request per action in flight,
/// every request carries an X-Req-Id so a retry after a dropped connection never runs twice.
final class HeadAPI {
    let base: URL
    private let session: URLSession
    private var inFlight = Set<String>()
    private let lock = NSLock()

    init(base: URL) {
        self.base = base
        let cfg = URLSessionConfiguration.default
        cfg.timeoutIntervalForRequest = 8
        cfg.requestCachePolicy = .reloadIgnoringLocalCacheData
        cfg.waitsForConnectivity = false
        session = URLSession(configuration: cfg)
    }

    /// The last Pi the app found (used by Siri / Shortcuts, which run without the app open).
    static var saved: HeadAPI {
        let host = UserDefaults.standard.string(forKey: "lastHost") ?? "proto.local"
        return HeadAPI(base: HeadFinder.baseURL(host))
    }

    func url(_ path: String) -> URL { URL(string: base.absoluteString + path) ?? base }

    struct Reply {
        let ok: Bool
        let status: Int
        let json: [String: Any]
        var error: String? { json["error"] as? String }
        var busy: Bool { json["busy"] as? Bool ?? false }
    }

    func get(_ path: String, timeout: TimeInterval = 6) async -> Reply {
        var req = URLRequest(url: url(path))
        req.timeoutInterval = timeout
        return await run(req, retry: true)
    }

    /// POST JSON. `key` merges identical taps: a second call while the first is on its way returns at once.
    @discardableResult
    func post(_ path: String, _ body: [String: Any], key: String? = nil, timeout: TimeInterval = 8) async -> Reply {
        let data = (try? JSONSerialization.data(withJSONObject: body, options: [.sortedKeys])) ?? Data("{}".utf8)
        let k = key ?? (path + " " + (String(data: data, encoding: .utf8) ?? ""))
        if !claim(k) { return Reply(ok: false, status: 409, json: ["busy": true]) }
        defer { release(k) }
        var req = URLRequest(url: url(path))
        req.httpMethod = "POST"
        req.timeoutInterval = timeout
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = data
        return await run(req, retry: true)
    }

    /// POST raw bytes (uploads, live frames). Never merged, never retried.
    func postData(_ path: String, _ data: Data, contentType: String = "application/octet-stream",
                  timeout: TimeInterval = 120) async -> Reply {
        var req = URLRequest(url: url(path))
        req.httpMethod = "POST"
        req.timeoutInterval = timeout
        req.setValue(contentType, forHTTPHeaderField: "Content-Type")
        req.httpBody = data
        return await run(req, retry: false)
    }

    func cmd(_ body: [String: Any], key: String? = nil) async -> Reply {
        await post("/api/cmd", body, key: key)
    }

    // MARK: -
    private func claim(_ k: String) -> Bool {
        lock.lock(); defer { lock.unlock() }
        return inFlight.insert(k).inserted
    }

    private func release(_ k: String) {
        lock.lock(); inFlight.remove(k); lock.unlock()
    }

    private func run(_ request: URLRequest, retry: Bool) async -> Reply {
        var req = request
        req.setValue(UUID().uuidString, forHTTPHeaderField: "X-Req-Id")
        for attempt in 0..<(retry ? 2 : 1) {
            do {
                let (data, resp) = try await session.data(for: req)
                let status = (resp as? HTTPURLResponse)?.statusCode ?? 0
                let json = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
                return Reply(ok: (200..<300).contains(status), status: status, json: json)
            } catch {
                if attempt == 0 && retry {
                    try? await Task.sleep(nanoseconds: 500_000_000)
                    continue
                }
                return Reply(ok: false, status: 0, json: ["error": "Can't reach the head"])
            }
        }
        return Reply(ok: false, status: 0, json: ["error": "Can't reach the head"])
    }

    /// Server-sent events from /events, one (event, data) pair at a time, until the stream ends.
    func events() -> AsyncThrowingStream<(String, Data), Error> {
        AsyncThrowingStream { continuation in
            let task = Task {
                var req = URLRequest(url: url("/events"))
                req.timeoutInterval = 60 * 60 * 24
                let cfg = URLSessionConfiguration.default
                cfg.timeoutIntervalForRequest = 45          // the Pi pings every 15 s
                cfg.timeoutIntervalForResource = 60 * 60 * 24
                let s = URLSession(configuration: cfg)
                do {
                    let (bytes, _) = try await s.bytes(for: req)
                    var event = "message"
                    var dataLines: [String] = []
                    for try await line in bytes.lines {
                        if line.hasPrefix("event:") {
                            event = line.dropFirst(6).trimmingCharacters(in: .whitespaces)
                        } else if line.hasPrefix("data:") {
                            dataLines.append(String(line.dropFirst(5)).trimmingCharacters(in: .whitespaces))
                            // the Pi sends one data line per event, so deliver it straight away
                            continuation.yield((event, Data(dataLines.joined(separator: "\n").utf8)))
                            dataLines = []
                            event = "message"
                        }
                    }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }
}
