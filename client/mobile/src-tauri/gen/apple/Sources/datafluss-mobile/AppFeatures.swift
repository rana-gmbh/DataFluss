// What the app adds to the server's web pages on iPhone and iPad. Called from Rust (src/ios.rs) through
// the @_cdecl functions at the end, and set up by WebHelpers.install.
//
// - The lock: with Face ID, Touch ID or the device code. When it is on, the app asks after a minute in
//   the background and when it starts, and hides the page in the app switcher meanwhile.
// - Quick actions on the Home Screen icon: the servers opened last.
// - Keyboard shortcuts on the iPad: reload, back, forward, the server list.

import LocalAuthentication
import UIKit
import WebKit

// MARK: - The lock

@MainActor
final class AppLock {
    static let shared = AppLock()

    private static let key = "lockEnabled"
    /// Back within this time, the app opens without asking.
    private static let grace: TimeInterval = 60

    var enabled: Bool {
        get { UserDefaults.standard.bool(forKey: Self.key) }
        set { UserDefaults.standard.set(newValue, forKey: Self.key) }
    }

    private var locked = false
    /// Ask once when the app comes back; after Cancel the cover's button asks again.
    private var askOnActive = false
    private var asking = false
    private var backgroundSince: Date?
    private var cover: UIWindow?
    private var observers: [NSObjectProtocol] = []

    func install() {
        guard observers.isEmpty else { return }
        let center = NotificationCenter.default
        observers.append(center.addObserver(forName: UIApplication.didEnterBackgroundNotification, object: nil, queue: .main) { _ in
            MainActor.assumeIsolated { AppLock.shared.didEnterBackground() }
        })
        observers.append(center.addObserver(forName: UIApplication.didBecomeActiveNotification, object: nil, queue: .main) { _ in
            MainActor.assumeIsolated { AppLock.shared.didBecomeActive() }
        })
        if enabled {
            locked = true
            askOnActive = true
            showCover()
            if UIApplication.shared.applicationState == .active { didBecomeActive() }
        }
    }

    private func didEnterBackground() {
        guard enabled else { return }
        if !locked { backgroundSince = Date() }
        // Before iOS takes the picture for the app switcher.
        showCover()
    }

    private func didBecomeActive() {
        if let webView = WebHelpers.shared.webView { KeyCommands.install(on: webView) }
        guard enabled else {
            hideCover()
            return
        }
        if !locked, let since = backgroundSince, Date().timeIntervalSince(since) >= Self.grace {
            locked = true
            askOnActive = true
        }
        backgroundSince = nil
        if locked {
            showCover()
            if askOnActive {
                askOnActive = false
                unlock()
            }
        } else {
            hideCover()
        }
    }

    /// Face ID, Touch ID or Optic ID when set up, else the device code.
    func unlock() {
        guard !asking else { return }
        asking = true
        let context = LAContext()
        context.localizedCancelTitle = Texts.text("cancel")
        context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: Texts.text("unlockReason")) { ok, error in
            DispatchQueue.main.async {
                MainActor.assumeIsolated {
                    let lock = AppLock.shared
                    lock.asking = false
                    // Without a device code nothing can unlock the app: the lock goes off rather than locking out.
                    let noCode = (error as? LAError)?.code == .passcodeNotSet
                    if noCode { lock.enabled = false }
                    if ok || noCode {
                        lock.locked = false
                        lock.hideCover()
                    }
                }
            }
        }
    }

    // A window of its own above everything, sheets and Quick Look included.
    /// At launch the app's scene may not be there yet: then the cover waits for it.
    private func showCover(attempt: Int = 0) {
        if let cover {
            cover.isHidden = false
            return
        }
        let scene = WebHelpers.shared.webView?.window?.windowScene
            ?? UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        guard let scene else {
            if attempt < 100 {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.02) {
                    MainActor.assumeIsolated {
                        let lock = AppLock.shared
                        if lock.locked || lock.backgroundSince != nil { lock.showCover(attempt: attempt + 1) }
                    }
                }
            }
            return
        }
        let window = UIWindow(windowScene: scene)
        window.windowLevel = .alert + 1
        window.rootViewController = CoverController()
        window.isHidden = false
        cover = window
    }

    private func hideCover() {
        cover?.isHidden = true
        cover = nil
    }

    /// Kind of unlocking this device offers: faceid, touchid, opticid, passcode or none.
    func kind() -> String {
        let context = LAContext()
        var error: NSError?
        if context.canEvaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, error: &error) {
            switch context.biometryType {
            case .faceID: return "faceid"
            case .touchID: return "touchid"
            default:
                if #available(iOS 17.0, *), context.biometryType == .opticID { return "opticid" }
                return "passcode"
            }
        }
        return context.canEvaluatePolicy(.deviceOwnerAuthentication, error: &error) ? "passcode" : "none"
    }

    /// Turning the lock on or off asks first, so that nobody else can switch it off.
    func set(_ on: Bool, done: @escaping (Bool, String) -> Void) {
        let context = LAContext()
        context.localizedCancelTitle = Texts.text("cancel")
        var error: NSError?
        guard context.canEvaluatePolicy(.deviceOwnerAuthentication, error: &error) else {
            return done(false, error?.localizedDescription ?? "")
        }
        context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: Texts.text(on ? "lockOnReason" : "lockOffReason")) { ok, error in
            DispatchQueue.main.async {
                MainActor.assumeIsolated {
                    if ok { AppLock.shared.enabled = on }
                    let code = (error as? LAError)?.code
                    let cancelled = code == .userCancel || code == .systemCancel || code == .appCancel
                    done(ok, ok || cancelled ? "" : error?.localizedDescription ?? "")
                }
            }
        }
    }
}

/// What the cover shows: the app's name and a button to unlock.
final class CoverController: UIViewController {
    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .systemGroupedBackground
        let symbol = UIImageView(image: UIImage(systemName: "lock.fill", withConfiguration: UIImage.SymbolConfiguration(pointSize: 44, weight: .regular)))
        symbol.tintColor = UIColor(red: 0x25 / 255, green: 0x53 / 255, blue: 0xeb / 255, alpha: 1)
        let title = UILabel()
        title.text = "DataFluss"
        title.font = .systemFont(ofSize: 28, weight: .bold)
        var configuration = UIButton.Configuration.filled()
        configuration.title = Texts.text("unlock")
        configuration.baseBackgroundColor = symbol.tintColor
        configuration.cornerStyle = .large
        configuration.buttonSize = .large
        let button = UIButton(configuration: configuration, primaryAction: UIAction { _ in
            MainActor.assumeIsolated { AppLock.shared.unlock() }
        })
        let stack = UIStackView(arrangedSubviews: [symbol, title, button])
        stack.axis = .vertical
        stack.alignment = .center
        stack.spacing = 18
        stack.setCustomSpacing(36, after: title)
        stack.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.centerXAnchor.constraint(equalTo: view.centerXAnchor),
            stack.centerYAnchor.constraint(equalTo: view.centerYAnchor),
        ])
    }
}

// MARK: - Quick actions on the Home Screen icon

enum QuickActions {
    static let openType = "de.rana.datafluss.mobile.open"

    /// [{id, title, subtitle}], the servers opened last first.
    @MainActor
    static func set(_ items: [[String: String]]) {
        UIApplication.shared.shortcutItems = items.prefix(4).compactMap { item in
            guard let id = item["id"], let title = item["title"] else { return nil }
            return UIApplicationShortcutItem(type: openType, localizedTitle: title, localizedSubtitle: item["subtitle"],
                                             icon: UIApplicationShortcutIcon(systemImageName: "server.rack"),
                                             userInfo: ["id": id as NSString])
        }
    }

    static func perform(_ item: UIApplicationShortcutItem) -> Bool {
        guard item.type == openType, let id = item.userInfo?["id"] as? String else { return false }
        guard let openShortcut else { return false }
        id.withCString { openShortcut($0) }
        return true
    }

    /// tao's delegates have no method for quick actions; this adds it to the app delegate's class and to
    /// the scene delegate's (when iOS runs the app with scenes).
    static func install() {
        if let delegate = UIApplication.shared.delegate as? NSObject, let delegateClass = object_getClass(delegate) {
            let block: @convention(block) (AnyObject, UIApplication, UIApplicationShortcutItem, @escaping @convention(block) (Bool) -> Void) -> Void = { _, _, item, done in
                done(perform(item))
            }
            class_addMethod(delegateClass, #selector(UIApplicationDelegate.application(_:performActionFor:completionHandler:)),
                            imp_implementationWithBlock(block), "v@:@@@?")
        }
        if let sceneClass = NSClassFromString("TaoSceneDelegate") {
            let block: @convention(block) (AnyObject, UIWindowScene, UIApplicationShortcutItem, @escaping @convention(block) (Bool) -> Void) -> Void = { _, _, item, done in
                done(perform(item))
            }
            class_addMethod(sceneClass, #selector(UIWindowSceneDelegate.windowScene(_:performActionFor:completionHandler:)),
                            imp_implementationWithBlock(block), "v@:@@@?")
        }
    }
}

// MARK: - Keyboard shortcuts on the iPad

@MainActor
enum KeyCommands {
    private static var installed = false

    private static let commands: [(input: String, flags: UIKeyModifierFlags, title: String, selector: Selector)] = [
        ("r", .command, "reload", NSSelectorFromString("dataflussReload:")),
        ("[", .command, "back", NSSelectorFromString("dataflussBack:")),
        ("]", .command, "forward", NSSelectorFromString("dataflussForward:")),
        ("l", [.command, .shift], "servers", NSSelectorFromString("dataflussServers:")),
    ]

    /// The commands go to the web view's view controller, which is in the responder chain of the page.
    static func install(on webView: WKWebView) {
        guard !installed, let controller = webView.window?.rootViewController,
              let controllerClass = object_getClass(controller) else { return }
        installed = true
        for command in commands {
            let action = command.selector
            let block: @convention(block) (AnyObject, AnyObject?) -> Void = { _, _ in
                MainActor.assumeIsolated { perform(action) }
            }
            class_addMethod(controllerClass, action, imp_implementationWithBlock(block), "v@:@")
            let key = UIKeyCommand(title: Texts.text(command.title), action: action, input: command.input, modifierFlags: command.flags)
            key.wantsPriorityOverSystemBehavior = true
            controller.addKeyCommand(key)
        }
    }

    private static func perform(_ action: Selector) {
        guard let webView = WebHelpers.shared.webView else { return }
        switch action {
        case NSSelectorFromString("dataflussReload:"): webView.reload()
        case NSSelectorFromString("dataflussBack:"): if webView.canGoBack { webView.goBack() }
        case NSSelectorFromString("dataflussForward:"): if webView.canGoForward { webView.goForward() }
        default: webView.load(URLRequest(url: URL(string: "datafluss-app://servers")!))
        }
    }
}

// MARK: - Rust's side (src/ios.rs)

public typealias ShortcutCallback = @convention(c) (UnsafePointer<CChar>) -> Void

/// Rust's function that opens a server of a quick action, by its id.
nonisolated(unsafe) var openShortcut: ShortcutCallback?

@_cdecl("datafluss_on_shortcut")
public func dataflussOnShortcut(_ callback: ShortcutCallback) {
    openShortcut = callback
}

private func onMainThread(_ work: @escaping @MainActor () -> Void) {
    if Thread.isMainThread {
        MainActor.assumeIsolated(work)
    } else {
        DispatchQueue.main.async { MainActor.assumeIsolated(work) }
    }
}

/// [{id, title, subtitle}] as JSON.
@_cdecl("datafluss_set_shortcuts")
public func dataflussSetShortcuts(_ json: UnsafePointer<CChar>) {
    let data = Data(String(cString: json).utf8)
    guard let items = (try? JSONSerialization.jsonObject(with: data)) as? [[String: String]] else { return }
    onMainThread { QuickActions.set(items) }
}

/// Calls back once: (context, 1 when the lock is on, the kind of unlocking, nil).
@_cdecl("datafluss_lock_info")
public func dataflussLockInfo(_ context: UnsafeMutableRawPointer?, _ callback: FetchCallback) {
    onMainThread {
        let lock = AppLock.shared
        let on: Int32 = lock.enabled ? 1 : 0
        lock.kind().withCString { callback(context, on, $0, nil) }
    }
}

/// Calls back once: (context, 1 when done, nil, the reason it was not or "" when cancelled).
@_cdecl("datafluss_set_lock")
public func dataflussSetLock(_ on: Int32, _ context: UnsafeMutableRawPointer?, _ callback: FetchCallback) {
    onMainThread {
        AppLock.shared.set(on != 0) { ok, reason in
            reason.withCString { callback(context, ok ? 1 : 0, nil, $0) }
        }
    }
}
