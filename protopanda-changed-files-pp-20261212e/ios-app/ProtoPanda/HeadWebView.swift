import SwiftUI
import UIKit
import WebKit

/// Shows the Pi's phone page (http://<pi>/app/) full screen, with native alerts, haptics,
/// pull to refresh, and links to other sites opened in Safari.
struct HeadWebView: UIViewRepresentable {
    let base: URL
    var path = "/app/"
    let onLost: () -> Void
    let onSearch: () -> Void
    let onChangeAddress: () -> Void

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.allowsInlineMediaPlayback = true
        config.mediaTypesRequiringUserActionForPlayback = []
        let content = WKUserContentController()
        content.add(WeakMessageHandler(context.coordinator), name: "native")
        content.addUserScript(WKUserScript(source: "window.PROTOPANDA_NATIVE = 1;",
                                           injectionTime: .atDocumentStart, forMainFrameOnly: true))
        config.userContentController = content

        let webView = WKWebView(frame: .zero, configuration: config)
        webView.navigationDelegate = context.coordinator
        webView.uiDelegate = context.coordinator
        let bg = UIColor(red: 0.055, green: 0.043, blue: 0.094, alpha: 1)
        webView.isOpaque = false
        webView.backgroundColor = bg
        webView.scrollView.backgroundColor = bg
        webView.scrollView.contentInsetAdjustmentBehavior = .never   // the page handles the notch itself
        webView.allowsBackForwardNavigationGestures = false
        webView.allowsLinkPreview = false
        if #available(iOS 16.4, *) { webView.isInspectable = true }

        let refresh = UIRefreshControl()
        refresh.tintColor = UIColor(red: 0.220, green: 0.776, blue: 1.0, alpha: 1)
        refresh.addTarget(context.coordinator, action: #selector(Coordinator.pulledToRefresh(_:)), for: .valueChanged)
        webView.scrollView.refreshControl = refresh

        context.coordinator.webView = webView
        webView.load(URLRequest(url: appURL, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 10))
        return webView
    }

    func updateUIView(_ webView: WKWebView, context: Context) {
        context.coordinator.parent = self
    }

    static func dismantleUIView(_ webView: WKWebView, coordinator: Coordinator) {
        webView.configuration.userContentController.removeScriptMessageHandler(forName: "native")
    }

    var appURL: URL { URL(string: base.absoluteString + path) ?? base }

    final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
        var parent: HeadWebView
        weak var webView: WKWebView?
        private var loadedOnce = false
        private let light = UIImpactFeedbackGenerator(style: .light)
        private let notify = UINotificationFeedbackGenerator()
        private var live: LiveSender?          // games on the page send their frames through the fast UDP path
        private var location: LocationFeeder?  // the radar's position: the page can't get it over http

        init(_ parent: HeadWebView) { self.parent = parent }

        deinit {
            live?.end()
            location?.stop()
        }

        /// Starts/stops location for the page and hands each fix to window.ppNativeLocation({...}).
        private func locationCommand(_ command: String) {
            if location == nil {
                let feeder = LocationFeeder()
                feeder.onFix = { [weak self] lat, lon, acc in
                    self?.toPage(String(format: "{\"lat\":%.6f,\"lon\":%.6f,\"acc\":%.0f}", lat, lon, acc))
                }
                feeder.onError = { [weak self] why in self?.toPage("{\"error\":\"\(why)\"}") }
                location = feeder
            }
            location?.handle(command)
        }

        private func toPage(_ json: String) {
            DispatchQueue.main.async { [weak self] in
                self?.webView?.evaluateJavaScript("window.ppNativeLocation && window.ppNativeLocation(\(json))")
            }
        }

        @objc func pulledToRefresh(_ sender: UIRefreshControl) {
            webView?.reload()
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.8) { sender.endRefreshing() }
        }

        // MARK: messages from the page (window.webkit.messageHandlers.native.postMessage({...}))
        func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
            guard let body = message.body as? [String: Any] else { return }
            if let haptic = body["haptic"] as? String {
                switch haptic {
                case "error": notify.notificationOccurred(.error)
                case "success": notify.notificationOccurred(.success)
                default: light.impactOccurred()
                }
            }
            if let b64 = body["frame"] as? String, let data = Data(base64Encoded: b64), data.count == FrameKit.byteCount {
                if live == nil { live = LiveSender(api: HeadAPI(base: parent.base)) }
                if live?.sending == false { live?.begin() }
                live?.send([UInt8](data))
            }
            if body["frameEnd"] != nil { live?.end() }
            if let cmd = body["location"] as? String { locationCommand(cmd) }
            if body["search"] != nil { parent.onSearch() }
            if body["address"] != nil { parent.onChangeAddress() }
        }

        // MARK: navigation
        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            guard let url = action.request.url else { return decisionHandler(.allow) }
            let scheme = url.scheme?.lowercased() ?? ""
            if ["about", "blob", "data"].contains(scheme) || url.host == parent.base.host {
                return decisionHandler(.allow)
            }
            // another site (e.g. the GitHub releases page): open it in Safari
            UIApplication.shared.open(url)
            decisionHandler(.cancel)
        }

        // A Pi that hasn't been updated yet has no /app/ page: show its full page instead.
        func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                     decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
            if let http = response.response as? HTTPURLResponse, http.statusCode == 404,
               response.isForMainFrame, http.url?.path.hasPrefix("/app") == true {
                decisionHandler(.cancel)
                webView.load(URLRequest(url: parent.base.appendingPathComponent("/")))
                return
            }
            decisionHandler(.allow)
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            loadedOnce = true
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            failed(error)
        }

        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
            failed(error)
        }

        private func failed(_ error: Error) {
            let e = error as NSError
            if e.domain == NSURLErrorDomain && e.code == NSURLErrorCancelled { return }
            parent.onLost()        // look for the Pi again (it may have moved between home Wi-Fi and hotspot)
        }

        func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
            webView.reload()
        }

        // MARK: window.open / target=_blank
        func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                     for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
            if let url = action.request.url {
                if url.host == parent.base.host { webView.load(action.request) } else { UIApplication.shared.open(url) }
            }
            return nil
        }

        // MARK: alert / confirm / prompt (WKWebView shows nothing without these)
        func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                     initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
            let alert = UIAlertController(title: nil, message: message, preferredStyle: .alert)
            alert.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler() })
            present(alert, from: webView) ?? completionHandler()
        }

        func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                     initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
            let alert = UIAlertController(title: nil, message: message, preferredStyle: .alert)
            alert.addAction(UIAlertAction(title: "Cancel", style: .cancel) { _ in completionHandler(false) })
            alert.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler(true) })
            present(alert, from: webView) ?? completionHandler(false)
        }

        func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
                     initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
            let alert = UIAlertController(title: nil, message: prompt, preferredStyle: .alert)
            alert.addTextField { $0.text = defaultText }
            alert.addAction(UIAlertAction(title: "Cancel", style: .cancel) { _ in completionHandler(nil) })
            alert.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler(alert.textFields?.first?.text) })
            present(alert, from: webView) ?? completionHandler(nil)
        }

        /// Returns nil (so the caller can answer the page itself) when there is nothing to present from.
        private func present(_ alert: UIAlertController, from view: UIView) -> Void? {
            guard var top = view.window?.rootViewController else { return nil }
            while let next = top.presentedViewController { top = next }
            top.present(alert, animated: true)
            return ()
        }
    }
}

/// WKUserContentController keeps a strong reference to its handlers; this breaks the cycle.
final class WeakMessageHandler: NSObject, WKScriptMessageHandler {
    weak var target: WKScriptMessageHandler?
    init(_ target: WKScriptMessageHandler) { self.target = target }
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        target?.userContentController(controller, didReceive: message)
    }
}
