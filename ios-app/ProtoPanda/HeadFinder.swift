import Foundation

/// Finds the head's Raspberry Pi on the network: the address you typed, the last one that worked,
/// proto.local (home Wi-Fi), and 10.42.0.1 (the Pi's own "ProtoPanda" hotspot), all tried at once.
@MainActor
final class HeadFinder: ObservableObject {
    enum State: Equatable {
        case searching
        case found(URL)
        case notFound
    }

    @Published var state: State = .searching
    @Published private(set) var customHost: String
    private var task: Task<Void, Never>?
    private let defaults = UserDefaults.standard

    init() {
        customHost = defaults.string(forKey: "customHost") ?? ""
    }

    private var lastHost: String? {
        get { defaults.string(forKey: "lastHost") }
        set { defaults.set(newValue, forKey: "lastHost") }
    }

    var candidates: [String] {
        var list: [String] = []
        let custom = customHost.trimmingCharacters(in: .whitespacesAndNewlines)
        if !custom.isEmpty { list.append(custom) }
        if let last = lastHost { list.append(last) }
        list.append(contentsOf: ["proto.local", "10.42.0.1"])
        var seen = Set<String>()
        return list.filter { seen.insert($0).inserted }
    }

    func search() {
        task?.cancel()
        state = .searching
        let hosts = candidates
        task = Task { [weak self] in
            for attempt in 0..<3 {
                if let host = await HeadFinder.firstReachable(hosts) {
                    guard let self = self, !Task.isCancelled else { return }
                    self.lastHost = host
                    self.state = .found(HeadFinder.baseURL(host))
                    return
                }
                if Task.isCancelled { return }
                if attempt < 2 { try? await Task.sleep(nanoseconds: 1_200_000_000) }
            }
            guard let self = self, !Task.isCancelled else { return }
            self.state = .notFound
        }
    }

    func useCustomHost(_ host: String) {
        customHost = host.trimmingCharacters(in: .whitespacesAndNewlines)
        defaults.set(customHost, forKey: "customHost")
        search()
    }

    nonisolated static func baseURL(_ host: String) -> URL {
        var h = host.trimmingCharacters(in: .whitespacesAndNewlines)
        if !h.lowercased().hasPrefix("http://") && !h.lowercased().hasPrefix("https://") { h = "http://" + h }
        while h.hasSuffix("/") { h.removeLast() }
        return URL(string: h) ?? URL(string: "http://proto.local")!
    }

    nonisolated static func firstReachable(_ hosts: [String]) async -> String? {
        await withTaskGroup(of: String?.self) { group -> String? in
            for host in hosts {
                group.addTask { (await HeadFinder.probe(host)) ? host : nil }
            }
            for await result in group {
                if let found = result {
                    group.cancelAll()
                    return found
                }
            }
            return nil
        }
    }

    nonisolated static func probe(_ host: String) async -> Bool {
        let url = baseURL(host).appendingPathComponent("api/state")
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 3)
        request.httpMethod = "GET"
        do {
            let (_, response) = try await URLSession.shared.data(for: request)
            return (response as? HTTPURLResponse)?.statusCode == 200
        } catch {
            return false
        }
    }
}
