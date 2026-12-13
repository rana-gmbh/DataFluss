// What wry's WKWebView leaves out on iOS, for DataFluss's web app. Called from Rust (src/ios.rs)
// through the @_cdecl functions at the end.
//
// - alert(), confirm() and prompt() as iOS alerts. Without them confirm() answers "no" at once.
// - target="_blank": a printout (a form posted into a new window, answered with a PDF) and other
//   downloads open in Quick Look, with Share, Print and Save to Files; pages of the same server open
//   in a sheet; other sites in Safari.
// - A page that cannot load (no network, server down) says so instead of doing nothing.
// - Swiping back and forward, a GET through URLSession (proxy, VPN and certificates as in the web
//   view), opening links in other apps, and forgetting one server's cookies.

import QuickLook
import UIKit
import WebKit

// MARK: - Texts

enum Texts {
    static var language = Texts.fromSystem()

    static func fromSystem() -> String {
        for tag in Locale.preferredLanguages {
            let code = tag.lowercased()
            if code.hasPrefix("de") { return "de" }
            if code.hasPrefix("zh") { return code.contains("hant") || code.contains("-tw") || code.contains("-hk") || code.contains("-mo") ? "zh-hant" : "zh-hans" }
            if code.hasPrefix("en") { return "en" }
        }
        return "en"
    }

    private static let table: [String: [String]] = [
        // de, en, zh-hans, zh-hant
        "ok": ["OK", "OK", "好", "好"],
        "cancel": ["Abbrechen", "Cancel", "取消", "取消"],
        "done": ["Fertig", "Done", "完成", "完成"],
        "servers": ["Serverliste", "Server list", "服务器列表", "伺服器列表"],
        "retry": ["Erneut versuchen", "Try again", "重试", "重試"],
        "notLoaded": ["Seite nicht geladen", "Page not loaded", "页面未加载", "頁面未載入"],
        "downloadFailed": ["Download fehlgeschlagen", "Download failed", "下载失败", "下載失敗"],
        "unlock": ["Entsperren", "Unlock", "解锁", "解鎖"],
        "unlockReason": ["DataFluss entsperren", "Unlock DataFluss", "解锁 DataFluss", "解鎖 DataFluss"],
        "lockOnReason": ["Sperre für DataFluss einschalten", "Turn on the lock for DataFluss", "为 DataFluss 开启锁定", "為 DataFluss 開啟鎖定"],
        "lockOffReason": ["Sperre für DataFluss ausschalten", "Turn off the lock for DataFluss", "关闭 DataFluss 的锁定", "關閉 DataFluss 的鎖定"],
        "reload": ["Neu laden", "Reload", "重新加载", "重新載入"],
        "back": ["Zurück", "Back", "后退", "上一頁"],
        "forward": ["Vorwärts", "Forward", "前进", "下一頁"],
    ]

    static func text(_ key: String) -> String {
        let column = ["de": 0, "en": 1, "zh-hans": 2, "zh-hant": 3][language] ?? 1
        return table[key]?[column] ?? key
    }
}

// MARK: - Presenting

@MainActor
func topController(for view: UIView?) -> UIViewController? {
    var controller = view?.window?.rootViewController
    if controller == nil {
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        controller = scenes.flatMap(\.windows).first(where: \.isKeyWindow)?.rootViewController
    }
    while let presented = controller?.presentedViewController, !presented.isBeingDismissed {
        controller = presented
    }
    return controller
}

/// iPad shows an action sheet as a popover, which needs an anchor.
@MainActor
func anchor(_ controller: UIViewController, on host: UIViewController) {
    if let popover = controller.popoverPresentationController {
        popover.sourceView = host.view
        popover.sourceRect = CGRect(x: host.view.bounds.midX, y: host.view.bounds.midY, width: 0, height: 0)
        popover.permittedArrowDirections = []
    }
}

// MARK: - The main web view

@MainActor
final class WebHelpers: NSObject, WKUIDelegate {
    static let shared = WebHelpers()

    weak var webView: WKWebView?
    /// wry's delegate, which still answers what this one does not (camera and microphone).
    var inner: WKUIDelegate?
    var popups: [Popup] = []
    var previews: [Preview] = []

    func install(on webView: WKWebView) {
        self.webView = webView
        if webView.uiDelegate !== self {
            inner = webView.uiDelegate
            webView.uiDelegate = self
        }
        // The page reports its colour and whether it reaches under the status bar (src/bridge.js).
        let contents = webView.configuration.userContentController
        contents.removeScriptMessageHandler(forName: PageLayout.name)
        contents.add(PageLayout(), name: PageLayout.name)
        webView.allowsBackForwardNavigationGestures = true
        // Long-pressing a link would offer to open it in Safari, where the user is not signed in.
        webView.allowsLinkPreview = false
        webView.scrollView.keyboardDismissMode = .interactive
        #if DEBUG
        if #available(iOS 16.4, *) { webView.isInspectable = true }
        #endif
        if let delegate = webView.navigationDelegate as? NSObject {
            addFailureReport(to: delegate, of: webView)
        }
        // AppFeatures.swift. The window may come a moment later.
        AppLock.shared.install()
        QuickActions.install()
        KeyCommands.install(on: webView)
        DispatchQueue.main.async { KeyCommands.install(on: webView) }
    }

    override func responds(to selector: Selector!) -> Bool {
        super.responds(to: selector) || (inner?.responds(to: selector) ?? false)
    }

    override func forwardingTarget(for selector: Selector!) -> Any? {
        if let inner, inner.responds(to: selector) { return inner }
        return super.forwardingTarget(for: selector)
    }

    /// wry's navigation delegate has no didFailProvisionalNavigation: a link tapped without network
    /// did nothing. This adds it to the delegate's class.
    private func addFailureReport(to delegate: NSObject, of webView: WKWebView) {
        guard let delegateClass = object_getClass(delegate) else { return }
        let selector = #selector(WKNavigationDelegate.webView(_:didFailProvisionalNavigation:withError:))
        let block: @convention(block) (AnyObject, WKWebView, WKNavigation?, NSError) -> Void = { _, view, _, error in
            MainActor.assumeIsolated { WebHelpers.shared.navigationFailed(view, error) }
        }
        class_addMethod(delegateClass, selector, imp_implementationWithBlock(block), "v@:@@@")
        // WebKit looks at the delegate's methods only when it is set.
        webView.navigationDelegate = delegate as? WKNavigationDelegate
    }

    func navigationFailed(_ view: WKWebView, _ error: NSError) {
        // Cancelled (another navigation, a download, a link the app handles itself): no failure.
        if error.domain == NSURLErrorDomain && error.code == NSURLErrorCancelled { return }
        if error.domain == "WebKitErrorDomain" && (error.code == 102 || error.code == 101) { return }
        let failing = error.userInfo[NSURLErrorFailingURLErrorKey] as? URL
        let alert = UIAlertController(title: Texts.text("notLoaded"), message: error.localizedDescription, preferredStyle: .alert)
        if let failing {
            alert.addAction(UIAlertAction(title: Texts.text("retry"), style: .default) { _ in view.load(URLRequest(url: failing)) })
        }
        if view.url?.scheme == "http" || view.url?.scheme == "https" {
            alert.addAction(UIAlertAction(title: Texts.text("servers"), style: .default) { _ in
                view.load(URLRequest(url: URL(string: "datafluss-app://servers")!))
            })
        }
        alert.addAction(UIAlertAction(title: Texts.text("ok"), style: .cancel))
        topController(for: view)?.present(alert, animated: true)
    }

    // MARK: alert(), confirm(), prompt()

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = UIAlertController(title: message, message: nil, preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: Texts.text("ok"), style: .default) { _ in completionHandler() })
        guard let host = topController(for: webView) else { return completionHandler() }
        host.present(alert, animated: true)
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = UIAlertController(title: message, message: nil, preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: Texts.text("cancel"), style: .cancel) { _ in completionHandler(false) })
        alert.addAction(UIAlertAction(title: Texts.text("ok"), style: .default) { _ in completionHandler(true) })
        guard let host = topController(for: webView) else { return completionHandler(false) }
        host.present(alert, animated: true)
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let alert = UIAlertController(title: prompt, message: nil, preferredStyle: .alert)
        alert.addTextField { field in field.text = defaultText }
        alert.addAction(UIAlertAction(title: Texts.text("cancel"), style: .cancel) { _ in completionHandler(nil) })
        alert.addAction(UIAlertAction(title: Texts.text("ok"), style: .default) { _ in completionHandler(alert.textFields?.first?.text ?? "") })
        guard let host = topController(for: webView) else { return completionHandler(nil) }
        host.present(alert, animated: true)
    }

    // MARK: target="_blank" and window.open()

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        guard let url = navigationAction.request.url else { return nil }
        let scheme = url.scheme?.lowercased() ?? ""
        let current = webView.url
        let sameServer = (scheme == "http" || scheme == "https") && url.host == current?.host && url.port == current?.port && scheme == current?.scheme
        if !sameServer {
            if scheme != "about" && scheme != "blob" && scheme != "javascript" {
                UIApplication.shared.open(url)
            }
            return nil
        }
        let popup = Popup(configuration: configuration)
        popups.append(popup)
        return popup.webView
    }

    func closed(_ popup: Popup) {
        popups.removeAll { $0 === popup }
    }

    // MARK: Quick Look

    func preview(_ file: URL, from view: UIView?) {
        let preview = Preview(file: file)
        previews.append(preview)
        let controller = QLPreviewController()
        controller.dataSource = preview
        controller.delegate = preview
        topController(for: view ?? webView)?.present(controller, animated: true)
    }

    func failed(_ error: Error, from view: UIView?) {
        let alert = UIAlertController(title: Texts.text("downloadFailed"), message: error.localizedDescription, preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: Texts.text("ok"), style: .default))
        topController(for: view ?? webView)?.present(alert, animated: true)
    }
}

final class Preview: NSObject, QLPreviewControllerDataSource, QLPreviewControllerDelegate {
    let file: URL

    init(file: URL) {
        self.file = file
    }

    func numberOfPreviewItems(in controller: QLPreviewController) -> Int { 1 }

    func previewController(_ controller: QLPreviewController, previewItemAt index: Int) -> QLPreviewItem { file as NSURL }

    func previewControllerDidDismiss(_ controller: QLPreviewController) {
        MainActor.assumeIsolated { WebHelpers.shared.previews.removeAll { $0 === self } }
    }
}

/// Receives { color: [red, green, blue], cover } from src/bridge.js when a page has loaded and when its
/// background changes.
final class PageLayout: NSObject, WKScriptMessageHandler {
    static let name = "dataflussPageLayout"

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, let view = message.webView,
              let body = message.body as? [String: Any], let rgb = body["color"] as? [NSNumber], rgb.count == 3 else { return }
        let color = UIColor(red: CGFloat(rgb[0].doubleValue) / 255, green: CGFloat(rgb[1].doubleValue) / 255,
                            blue: CGFloat(rgb[2].doubleValue) / 255, alpha: 1)
        view.backgroundColor = color
        view.superview?.backgroundColor = color
        // A page with viewport-fit=cover keeps clear of the status bar and the home indicator itself
        // (env(safe-area-inset-*)); any other (an older server) is kept inside them.
        let behavior: UIScrollView.ContentInsetAdjustmentBehavior = (body["cover"] as? Bool ?? false) ? .never : .automatic
        if view.scrollView.contentInsetAdjustmentBehavior != behavior {
            view.scrollView.contentInsetAdjustmentBehavior = behavior
        }
    }
}

// MARK: - A new window

/// The web view WebKit asked for. It loads the request (also a form's POST) with the opener's
/// configuration, so it shares the sign-in. A PDF or another file becomes a download shown in Quick
/// Look and the window is never shown; a page shows in a sheet.
@MainActor
final class Popup: NSObject, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate, UIAdaptivePresentationControllerDelegate {
    let webView: WKWebView
    private var sheet: UINavigationController?
    private var file: URL?
    private var titleObservation: NSKeyValueObservation?

    init(configuration: WKWebViewConfiguration) {
        webView = WKWebView(frame: .zero, configuration: configuration)
        super.init()
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.allowsBackForwardNavigationGestures = true
        webView.allowsLinkPreview = false
    }

    private func show() {
        guard sheet == nil, let host = topController(for: WebHelpers.shared.webView) else { return }
        let page = UIViewController()
        page.view = webView
        page.navigationItem.rightBarButtonItem = UIBarButtonItem(title: Texts.text("done"), style: .done, target: self, action: #selector(done))
        titleObservation = webView.observe(\.title, options: [.initial, .new]) { [weak page] view, _ in
            MainActor.assumeIsolated { page?.navigationItem.title = view.title }
        }
        let navigation = UINavigationController(rootViewController: page)
        navigation.modalPresentationStyle = .pageSheet
        navigation.presentationController?.delegate = self
        sheet = navigation
        host.present(navigation, animated: true)
    }

    @objc private func done() {
        sheet?.dismiss(animated: true) { [weak self] in self?.finish() }
    }

    private func finish() {
        titleObservation = nil
        webView.stopLoading()
        WebHelpers.shared.closed(self)
    }

    nonisolated func presentationControllerDidDismiss(_ presentationController: UIPresentationController) {
        MainActor.assumeIsolated { finish() }
    }

    func webViewDidClose(_ webView: WKWebView) {
        if sheet != nil { done() } else { finish() }
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction, decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void) {
        if navigationAction.shouldPerformDownload { return decisionHandler(.download) }
        if let url = navigationAction.request.url, navigationAction.navigationType == .linkActivated,
           navigationAction.targetFrame?.isMainFrame ?? true, url.host != webView.url?.host {
            UIApplication.shared.open(url)
            return decisionHandler(.cancel)
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse, decisionHandler: @escaping @MainActor (WKNavigationResponsePolicy) -> Void) {
        guard navigationResponse.isForMainFrame else { return decisionHandler(.allow) }
        let response = navigationResponse.response
        let disposition = (response as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Disposition") ?? ""
        let attachment = disposition.split(separator: ";").first?.trimmingCharacters(in: .whitespaces).lowercased() == "attachment"
        if !navigationResponse.canShowMIMEType || attachment || response.mimeType == "application/pdf" {
            return decisionHandler(.download)
        }
        show()
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        let error = error as NSError
        if error.domain == NSURLErrorDomain && error.code == NSURLErrorCancelled { return }
        if error.domain == "WebKitErrorDomain" && error.code == 102 { return } // became a download
        WebHelpers.shared.navigationFailed(webView, error)
        if sheet == nil { finish() }
    }

    // Alerts of the page in the sheet.
    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        WebHelpers.shared.webView(webView, runJavaScriptAlertPanelWithMessage: message, initiatedByFrame: frame, completionHandler: completionHandler)
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        WebHelpers.shared.webView(webView, runJavaScriptConfirmPanelWithMessage: message, initiatedByFrame: frame, completionHandler: completionHandler)
    }

    // MARK: WKDownloadDelegate

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String, completionHandler: @escaping @MainActor (URL?) -> Void) {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("Downloads/\(UUID().uuidString)", isDirectory: true)
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let name = suggestedFilename.replacingOccurrences(of: "/", with: "-")
        let target = folder.appendingPathComponent(name.isEmpty ? "Download" : name)
        file = target
        completionHandler(target)
    }

    func downloadDidFinish(_ download: WKDownload) {
        if let file { WebHelpers.shared.preview(file, from: sheet?.view) }
        if sheet == nil { finish() }
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        WebHelpers.shared.failed(error, from: sheet?.view)
        if sheet == nil { finish() }
    }
}

// MARK: - Called from Rust (src/ios.rs)

public typealias FetchCallback = @convention(c) (UnsafeMutableRawPointer?, Int32, UnsafePointer<CChar>?, UnsafePointer<CChar>?) -> Void

private let session: URLSession = {
    let configuration = URLSessionConfiguration.ephemeral
    configuration.timeoutIntervalForRequest = 15
    configuration.timeoutIntervalForResource = 30
    configuration.httpCookieStorage = nil
    return URLSession(configuration: configuration)
}()

private func onMain(_ work: @escaping @MainActor () -> Void) {
    if Thread.isMainThread {
        MainActor.assumeIsolated(work)
    } else {
        DispatchQueue.main.async { MainActor.assumeIsolated(work) }
    }
}

@_cdecl("datafluss_install_webview")
public func dataflussInstallWebView(_ pointer: UnsafeMutableRawPointer?) {
    guard let pointer else { return }
    let webView = Unmanaged<WKWebView>.fromOpaque(pointer).takeUnretainedValue()
    onMain { WebHelpers.shared.install(on: webView) }
}

/// Calls back once: (context, HTTP status or 0, the URL that answered, body or the reason).
@_cdecl("datafluss_fetch")
public func dataflussFetch(_ address: UnsafePointer<CChar>, _ context: UnsafeMutableRawPointer?, _ callback: FetchCallback) {
    let text = String(cString: address)
    guard let url = URL(string: text) else {
        "Ungültige Adresse".withCString { callback(context, 0, nil, $0) }
        return
    }
    var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 15)
    request.setValue("application/json", forHTTPHeaderField: "Accept")
    session.dataTask(with: request) { data, response, error in
        if let error {
            error.localizedDescription.withCString { callback(context, 0, nil, $0) }
            return
        }
        let status = Int32((response as? HTTPURLResponse)?.statusCode ?? 0)
        let answered = response?.url?.absoluteString ?? text
        let body = String(decoding: (data ?? Data()).prefix(1_000_000), as: UTF8.self)
        answered.withCString { answeredText in
            body.withCString { bodyText in callback(context, status, answeredText, bodyText) }
        }
    }.resume()
}

@_cdecl("datafluss_present_file")
public func dataflussPresentFile(_ path: UnsafePointer<CChar>) {
    let file = URL(fileURLWithPath: String(cString: path))
    onMain { WebHelpers.shared.preview(file, from: nil) }
}

@_cdecl("datafluss_open_external")
public func dataflussOpenExternal(_ address: UnsafePointer<CChar>) {
    guard let url = URL(string: String(cString: address)) else { return }
    onMain { UIApplication.shared.open(url) }
}

@_cdecl("datafluss_set_language")
public func dataflussSetLanguage(_ code: UnsafePointer<CChar>) {
    let language = String(cString: code)
    onMain { Texts.language = ["de", "en", "zh-hans", "zh-hant"].contains(language) ? language : Texts.fromSystem() }
}

/// Signs out on this device: removes the server's cookies, and the stored data of its site.
@_cdecl("datafluss_forget_site")
public func dataflussForgetSite(_ hostPointer: UnsafePointer<CChar>) {
    let host = String(cString: hostPointer).lowercased()
    onMain {
        let store = WKWebsiteDataStore.default()
        store.httpCookieStore.getAllCookies { cookies in
            for cookie in cookies {
                let domain = cookie.domain.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: "."))
                // The server's own cookies, and ones it set for its parent domain (not for a bare "de").
                if domain == host || (domain.contains(".") && host.hasSuffix("." + domain)) {
                    store.httpCookieStore.delete(cookie)
                }
            }
        }
        var types = WKWebsiteDataStore.allWebsiteDataTypes()
        types.remove(WKWebsiteDataTypeCookies)
        store.fetchDataRecords(ofTypes: types) { records in
            let matching = records.filter { record in
                let name = record.displayName.lowercased()
                return name == host || host.hasSuffix("." + name)
            }
            store.removeData(ofTypes: types, for: matching) {}
        }
    }
}
