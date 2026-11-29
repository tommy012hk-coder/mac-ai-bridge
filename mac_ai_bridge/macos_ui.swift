import AppKit
import ApplicationServices
import CoreGraphics
import Foundation
import ScreenCaptureKit
import Vision

struct BridgeFailure: Error, CustomStringConvertible {
    let description: String
}


// Copilot policy is deterministic and exercised without UI by --copilot-policy-fixtures.
// No alphabetic/numeric content means punctuation/loading, never an answer.
func copilotHasText(_ text: String) -> Bool {
    text.unicodeScalars.contains { CharacterSet.alphanumerics.contains($0) }
}

struct CopilotWaitPolicy {
    var previous = ""
    var lastChange: TimeInterval = 0
    var placeholderSince: TimeInterval? = nil
    var sawText = false

    mutating func observe(at elapsed: TimeInterval, text: String,
                          completed: Bool, generating: Bool) -> String {
        if elapsed >= 180 { return "fail:timeout" }
        guard copilotHasText(text) else {
            if !sawText {
                if placeholderSince == nil { placeholderSince = elapsed }
                if elapsed - placeholderSince! >= 20 { return "fail:placeholder" }
            }
            previous = ""
            lastChange = elapsed
            return "wait"
        }
        sawText = true
        if text != previous || generating {
            previous = text
            lastChange = elapsed
        }
        return completed && !generating && elapsed - lastChange >= 8 ? "capture" : "wait"
    }
}


func copilotCanonical(_ text: String) -> String {
    String(text.unicodeScalars.filter { !CharacterSet.whitespacesAndNewlines.contains($0) })
}

func copilotClean(_ text: String) -> Bool {
    copilotHasText(text) && !text.contains("\u{FFFD}") &&
        !text.unicodeScalars.contains { CharacterSet.controlCharacters.contains($0) &&
            !CharacterSet.whitespacesAndNewlines.contains($0) }
}

// Both independent AX representations must agree in full, not only at the end.
// Copy may contain formatting, but must contain exactly the same readable content.
// Otherwise retain the complete AX title, never a suspect partial Copy/OCR result.
func copilotVerifiedReply(copy: String?, title: String, fragments: [String]) -> (String, String)? {
    guard copilotClean(title), !fragments.isEmpty,
          fragments.allSatisfy({ !$0.contains("\u{FFFD}") }),
          copilotCanonical(title) == copilotCanonical(fragments.joined(separator: " ")) else { return nil }
    if let copied = copy?.trimmingCharacters(in: .whitespacesAndNewlines),
       copilotClean(copied), copilotCanonical(copied) == copilotCanonical(title) {
        return ("copy", copied)
    }
    return ("ax", title.trimmingCharacters(in: .whitespacesAndNewlines))
}


struct CopilotTextNode {
    let role: String
    let text: String
    let children: [CopilotTextNode]
    init(role: String, text: String, children: [CopilotTextNode]) {
        self.role = role; self.text = text; self.children = children
    }
    init(fixture: [String: Any]) {
        role = fixture["role"] as? String ?? ""
        text = fixture["text"] as? String ?? ""
        children = (fixture["children"] as? [[String: Any]] ?? []).map { CopilotTextNode(fixture: $0) }
    }
}

func copilotRender(_ node: CopilotTextNode) -> (display: String, plain: String) {
    if ["AXButton", "AXCheckBox", "AXPopUpButton", "AXToolbar"].contains(node.role) { return ("", "") }
    if node.role == "AXStaticText" { return (node.text, node.text) }
    if node.role == "AXListMarker" { return (node.text.trimmingCharacters(in: .whitespacesAndNewlines) + " ", "") }
    let rendered = node.children.map { copilotRender($0) }.filter { !$0.display.isEmpty }
    let raw = rendered.map { $0.plain }.joined()
    if node.role == "AXHeading" && (raw == "Copilot said:" || node.text == "Copilot said:") { return ("", "") }
    if rendered.isEmpty { return node.role == "AXHeading" ? (node.text, node.text) : ("", "") }
    let inline = node.children.contains { $0.role == "AXStaticText" || $0.role == "AXListMarker" }
    let separator = node.role == "AXList" ? "\n" : (inline ? "" : "\n\n")
    return (rendered.map { $0.display }.joined(separator: separator), raw)
}

func runCopilotPolicyFixtures() throws {
    let input = FileHandle.standardInput.readDataToEndOfFile()
    guard let samples = try JSONSerialization.jsonObject(with: input) as? [[String: Any]] else {
        throw BridgeFailure(description: "Expected capture-policy samples")
    }
    var policy = CopilotWaitPolicy()
    let results = samples.map { sample -> String in
        if let fixture = sample["render"] as? [String: Any] {
            return copilotRender(CopilotTextNode(fixture: fixture)).display
        }
        if sample["stitch"] as? Bool == true {
            return copilotStitch(sample["previous"] as? [String] ?? [], sample["page"] as? [String] ?? [])?
                .joined(separator: "\n") ?? "fail:overlap"
        }
        if sample["validate"] as? Bool == true {
            if let (method, text) = copilotVerifiedReply(copy: sample["copy"] as? String,
                    title: sample["title"] as? String ?? "",
                    fragments: sample["fragments"] as? [String] ?? []) {
                return method + ":" + text
            }
            return "fail:unverified"
        }
        return policy.observe(at: sample["at"] as? Double ?? 0,
                       text: sample["text"] as? String ?? "",
                       completed: sample["completed"] as? Bool ?? false,
                       generating: sample["generating"] as? Bool ?? false)
    }
    let output = try JSONSerialization.data(withJSONObject: results)
    print(String(decoding: output, as: UTF8.self))
}

func postKey(_ code: CGKeyCode, flags: CGEventFlags = []) throws {
    guard let source = CGEventSource(stateID: .hidSystemState),
          let down = CGEvent(keyboardEventSource: source, virtualKey: code, keyDown: true),
          let up = CGEvent(keyboardEventSource: source, virtualKey: code, keyDown: false) else {
        throw BridgeFailure(description: "Could not create a macOS keyboard event")
    }
    down.flags = flags
    up.flags = flags
    down.post(tap: .cghidEventTap)
    up.post(tap: .cghidEventTap)
}

func postClick(_ point: CGPoint) throws {
    guard let source = CGEventSource(stateID: .hidSystemState),
          let down = CGEvent(mouseEventSource: source, mouseType: .leftMouseDown, mouseCursorPosition: point, mouseButton: .left),
          let up = CGEvent(mouseEventSource: source, mouseType: .leftMouseUp, mouseCursorPosition: point, mouseButton: .left) else {
        throw BridgeFailure(description: "Could not create a macOS mouse event")
    }
    down.post(tap: .cghidEventTap)
    up.post(tap: .cghidEventTap)
}

func captureWindow(bundleID: String) async throws -> (CGImage, CGRect) {
    let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
    let application = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID).first
    let windows = CGWindowListCopyWindowInfo(.optionOnScreenOnly, kCGNullWindowID) as? [[String: Any]] ?? []
    let frontmostWindowID = windows.first { info in
        guard let pid = info[kCGWindowOwnerPID as String] as? pid_t,
              let layer = info[kCGWindowLayer as String] as? Int,
              layer == 0,
              let bounds = info[kCGWindowBounds as String] as? [String: CGFloat],
              (bounds["Width"] ?? 0) > 300,
              (bounds["Height"] ?? 0) > 300 else {
            return false
        }
        return application?.processIdentifier == pid
    }?[kCGWindowNumber as String] as? CGWindowID
    guard let window = content.windows.first(where: {
        $0.owningApplication?.bundleIdentifier == bundleID &&
        (frontmostWindowID == nil || $0.windowID == frontmostWindowID)
    }) else {
        throw BridgeFailure(description: "No visible app window found; bring the target app window onto the current desktop")
    }
    let filter = SCContentFilter(desktopIndependentWindow: window)
    let configuration = SCStreamConfiguration()
    configuration.width = max(1, Int(window.frame.width * 2))
    configuration.height = max(1, Int(window.frame.height * 2))
    configuration.showsCursor = false
    let image = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: configuration)
    return (image, window.frame)
}

func recognizeText(_ image: CGImage) throws -> [String] {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = true
    try VNImageRequestHandler(cgImage: image).perform([request])
    return (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }
}

func saveClipboard(_ pasteboard: NSPasteboard) -> [[(NSPasteboard.PasteboardType, Data)]] {
    (pasteboard.pasteboardItems ?? []).map { item in
        item.types.compactMap { type in
            item.data(forType: type).map { (type, $0) }
        }
    }
}

func restoreClipboard(_ pasteboard: NSPasteboard, savedItems: [[(NSPasteboard.PasteboardType, Data)]]) {
    pasteboard.clearContents()
    let items = savedItems.compactMap { savedItem -> NSPasteboardItem? in
        let item = NSPasteboardItem()
        for (type, data) in savedItem {
            item.setData(data, forType: type)
        }
        return savedItem.isEmpty ? nil : item
    }
    if !items.isEmpty {
        pasteboard.writeObjects(items)
    }
}

func currentText(bundleID: String) async throws -> [String] {
    let (image, _) = try await captureWindow(bundleID: bundleID)
    return try recognizeText(image)
}

func waitForPermission(_ permission: () -> Bool, request: () -> Bool) async -> Bool {
    if permission() {
        return true
    }
    _ = request()
    for _ in 0..<30 {
        try? await Task.sleep(for: .seconds(1))
        if permission() {
            return true
        }
    }
    return false
}


// MARK: - M365 Copilot only (observed English turn markers / zh-Hant controls).
let m365CopilotBundleID = "com.microsoft.m365copilot"

func axValue(_ element: AXUIElement, _ key: String) -> CFTypeRef? {
    var value: CFTypeRef?
    return AXUIElementCopyAttributeValue(element, key as CFString, &value) == .success ? value : nil
}

final class CopilotAXNode {
    let element: AXUIElement
    let role: String
    let title: String
    let text: String
    let label: String
    var children: [CopilotAXNode] = []
    init(_ element: AXUIElement) {
        self.element = element
        role = axValue(element, kAXRoleAttribute) as? String ?? ""
        title = axValue(element, kAXTitleAttribute) as? String ?? ""
        text = axValue(element, kAXValueAttribute) as? String ?? ""
        label = axValue(element, kAXDescriptionAttribute) as? String ?? ""
    }
    var flattened: [CopilotAXNode] { [self] + children.flatMap { $0.flattened } }
}

struct CopilotAXSnapshot {
    let nodes: [CopilotAXNode]
    var userTurns: [CopilotAXNode] {
        nodes.filter { $0.role == "AXGroup" && $0.title.hasPrefix("You said:") }
    }
    var assistantTurns: [CopilotAXNode] {
        nodes.filter { $0.role == "AXGroup" && $0.title.hasPrefix("Copilot said:") }
    }
    var generating: Bool {
        let labels = ["Stop generating", "Stop responding", "停止產生", "停止生成", "停止回應"]
        return nodes.contains { node in
            node.role == "AXButton" && labels.contains(where: { node.title == $0 || node.label == $0 })
        }
    }
}

func copilotAXSnapshot(app: NSRunningApplication, deadline: Date) throws -> CopilotAXSnapshot {
    guard app.bundleIdentifier == m365CopilotBundleID, AXIsProcessTrusted() else {
        throw BridgeFailure(description: "Copilot capture requires existing Accessibility access; no settings were changed")
    }
    let root = AXUIElementCreateApplication(app.processIdentifier)
    AXUIElementSetMessagingTimeout(root, 0.3)
    let windows = axValue(root, kAXWindowsAttribute) as? [AXUIElement] ?? []
    guard windows.count == 1, let window = windows.first else {
        throw BridgeFailure(description: "Copilot capture requires exactly one app window to avoid reading the wrong conversation")
    }
    var count = 0
    func read(_ e: AXUIElement, _ depth: Int) throws -> CopilotAXNode {
        guard Date() < deadline, depth < 80, count < 6000 else {
            throw BridgeFailure(description: "Copilot AX tree was incomplete or exceeded its capture deadline")
        }
        count += 1
        let node = CopilotAXNode(e)
        var children: CFTypeRef?
        let status = AXUIElementCopyAttributeValue(e, kAXChildrenAttribute as CFString, &children)
        guard status == .success || status == .noValue || status == .attributeUnsupported else {
            throw BridgeFailure(description: "Copilot AX children were unreadable; refusing partial text")
        }
        node.children = try (children as? [AXUIElement] ?? []).map { try read($0, depth + 1) }
        return node
    }
    return CopilotAXSnapshot(nodes: try read(window, 0).flattened)
}

func copilotBody(_ turn: CopilotAXNode) -> String {
    String(turn.title.dropFirst("Copilot said:".count)).trimmingCharacters(in: .whitespacesAndNewlines)
}

func copilotBodyNodes(_ turn: CopilotAXNode) -> [CopilotAXNode] {
    let excluded: Set<String> = ["AXButton", "AXCheckBox", "AXPopUpButton", "AXToolbar", "AXListMarker"]
    func collect(_ node: CopilotAXNode) -> [CopilotAXNode] {
        if excluded.contains(node.role) || (node.role == "AXHeading" && node.title == "Copilot said:") { return [] }
        if node.role == "AXStaticText" { return node.text.isEmpty ? [] : [node] }
        return node.children.flatMap { collect($0) }
    }
    return collect(turn)
}

func copilotCopyButton(_ turn: CopilotAXNode) -> CopilotAXNode? {
    let labels: Set<String> = ["複製回應", "Copy response"]
    let controls = turn.flattened.filter {
        $0.role == "AXButton" && (labels.contains($0.title) || labels.contains($0.label))
    }
    return controls.count == 1 ? controls.first : nil
}

func requireCopilotActive(_ app: NSRunningApplication) throws {
    guard app.bundleIdentifier == m365CopilotBundleID,
          NSWorkspace.shared.frontmostApplication?.processIdentifier == app.processIdentifier else {
        throw BridgeFailure(description: "Copilot lost focus; refusing to type or copy in another app")
    }
}

func copyCopilotReply(_ turn: CopilotAXNode, app: NSRunningApplication, deadline: Date) async throws -> String? {
    guard let button = copilotCopyButton(turn), Date() < deadline else { return nil }
    guard NSWorkspace.shared.frontmostApplication?.processIdentifier == app.processIdentifier else { return nil }
    let pb = NSPasteboard.general
    let saved = saveClipboard(pb)
    defer { restoreClipboard(pb, savedItems: saved) }
    pb.clearContents()
    let initialChange = pb.changeCount
    guard AXUIElementPerformAction(button.element, kAXPressAction as CFString) == .success else { return nil }
    let copyDeadline = min(deadline, Date().addingTimeInterval(2))
    while Date() < copyDeadline {
        if pb.changeCount != initialChange, let text = pb.string(forType: .string), !text.isEmpty { return text }
        try await Task.sleep(for: .milliseconds(100))
    }
    return nil
}

func axRect(_ node: CopilotAXNode) -> CGRect? {
    guard let p = axValue(node.element, kAXPositionAttribute), CFGetTypeID(p) == AXValueGetTypeID(),
          let s = axValue(node.element, kAXSizeAttribute), CFGetTypeID(s) == AXValueGetTypeID() else { return nil }
    var point = CGPoint.zero
    var size = CGSize.zero
    guard AXValueGetValue(p as! AXValue, .cgPoint, &point),
          AXValueGetValue(s as! AXValue, .cgSize, &size) else { return nil }
    return CGRect(origin: point, size: size)
}

func copilotStitch(_ accumulated: [String], _ page: [String]) -> [String]? {
    if accumulated.isEmpty { return page }
    guard !page.isEmpty else { return nil }
    for overlap in stride(from: min(accumulated.count, page.count), through: 1, by: -1) {
        if Array(accumulated.suffix(overlap)) == Array(page.prefix(overlap)) {
            return accumulated + page.dropFirst(overlap)
        }
    }
    return nil
}

// OCR is never authoritative. Even high-confidence OCR must agree with the full
// semantic reply boundary. Without that evidence we fail, not return a screenshot.
func copilotOCR(_ turn: CopilotAXNode, app: NSRunningApplication, deadline: Date) async throws -> String? {
    let parts = copilotBodyNodes(turn)
    guard !parts.isEmpty, CGPreflightScreenCaptureAccess() else { return nil }
    var stitched: [String] = []
    for part in parts {
        try requireCopilotActive(app)
        guard Date() < deadline,
              AXUIElementPerformAction(part.element, "AXScrollToVisible" as CFString) == .success else { return nil }
        try await Task.sleep(for: .milliseconds(150))
        let (image, frame) = try await captureWindow(bundleID: m365CopilotBundleID)
        let bodyBounds = parts.compactMap { axRect($0) }.reduce(CGRect.null) { $0.union($1) }.intersection(frame)
        guard !bodyBounds.isNull, bodyBounds.width > 10, bodyBounds.height > 10 else { return nil }
        let sx = CGFloat(image.width) / frame.width
        let sy = CGFloat(image.height) / frame.height
        let crop = CGRect(x: (bodyBounds.minX - frame.minX) * sx, y: (bodyBounds.minY - frame.minY) * sy,
                          width: bodyBounds.width * sx, height: bodyBounds.height * sy)
        guard let cropped = image.cropping(to: crop) else { return nil }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cropped).perform([request])
        let observations = request.results ?? []
        guard !observations.isEmpty, observations.allSatisfy({ ($0.topCandidates(1).first?.confidence ?? 0) >= 0.99 }) else { return nil }
        let page = observations.compactMap { $0.topCandidates(1).first?.string }.map { line in
            line.trimmingCharacters(in: .whitespacesAndNewlines)
                .replacingOccurrences(of: "^Copilot said:\\s*|^[•·]\\s+", with: "", options: .regularExpression)
        }.filter { !$0.isEmpty }
        guard let merged = copilotStitch(stitched, page) else { return nil }
        stitched = merged
    }
    let text = stitched.joined(separator: "\n")
    guard copilotClean(text), copilotCanonical(text) == copilotCanonical(copilotBody(turn)) else { return nil }
    return text
}

func captureCopilotReply(_ turn: CopilotAXNode, app: NSRunningApplication, deadline: Date) async throws -> (String, String, String?) {
    let copied = try await copyCopilotReply(turn, app: app, deadline: deadline)
    if let result = copilotVerifiedReply(copy: copied, title: copilotBody(turn),
                                        fragments: copilotBodyNodes(turn).map { $0.text }) {
        if result.0 == "copy" { return (result.0, result.1, copied) }
        func semantic(_ node: CopilotAXNode) -> CopilotTextNode {
            CopilotTextNode(role: node.role, text: node.text,
                            children: node.children.map { semantic($0) })
        }
        let rendered = copilotRender(semantic(turn))
        if copilotCanonical(rendered.plain) == copilotCanonical(copilotBody(turn)) {
            return ("ax", rendered.display.trimmingCharacters(in: .whitespacesAndNewlines), copied)
        }
    }
    if let ocr = try await copilotOCR(turn, app: app, deadline: deadline) { return ("ocr-verified", ocr, copied) }
    throw BridgeFailure(description: "Copilot Copy/AX/OCR could not prove a complete clean assistant reply; no partial text returned")
}

func askM365Copilot(app: NSRunningApplication, prompt: String, timeout: TimeInterval) async throws {
    guard AXIsProcessTrusted(), CGPreflightPostEventAccess() else {
        throw BridgeFailure(description: "Copilot requires existing Accessibility/keyboard access; no permission settings were changed")
    }
    guard app.activate(options: [.activateAllWindows]) else { throw BridgeFailure(description: "Could not activate Copilot") }
    try await Task.sleep(for: .seconds(1))
    let before = try copilotAXSnapshot(app: app, deadline: Date().addingTimeInterval(10))
    let inputs = before.nodes.filter {
        $0.role == "AXTextArea" && (["傳送訊息給 Copilot", "Message Copilot"].contains($0.title) ||
                                  ["傳送訊息給 Copilot", "Message Copilot"].contains($0.label))
    }
    guard inputs.count == 1, let input = inputs.first, input.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
          AXUIElementSetAttributeValue(input.element, kAXFocusedAttribute as CFString, kCFBooleanTrue) == .success,
          axValue(input.element, kAXFocusedAttribute) as? Bool == true else {
        throw BridgeFailure(description: "Could not uniquely focus an empty Copilot message input; existing text was left untouched")
    }
    try requireCopilotActive(app)
    let pb = NSPasteboard.general
    let saved = saveClipboard(pb)
    do {
        defer { restoreClipboard(pb, savedItems: saved) }
        pb.clearContents()
        guard pb.setString(prompt, forType: .string) else { throw BridgeFailure(description: "Could not copy prompt") }
        try postKey(9, flags: [.maskCommand])
        try await Task.sleep(for: .milliseconds(300))
    }
    try requireCopilotActive(app)
    // Confirm the exact prompt landed in the intended control before submitting.
    guard copilotCanonical(axValue(input.element, kAXValueAttribute) as? String ?? "") == copilotCanonical(prompt) else {
        throw BridgeFailure(description: "Copilot input did not contain the exact prompt; nothing was submitted")
    }
    let started = Date()
    let deadline = started.addingTimeInterval(min(180, timeout))
    try postKey(36)
    var policy = CopilotWaitPolicy()
    _ = policy.observe(at: 0, text: "", completed: false, generating: false)
    while Date() < deadline {
        try await Task.sleep(for: .seconds(2))
        let snapshot = try copilotAXSnapshot(app: app, deadline: deadline)
        let correlated = snapshot.userTurns.count == before.userTurns.count + 1 &&
            snapshot.userTurns.last.map { copilotCanonical(String($0.title.dropFirst("You said:".count))) == copilotCanonical(prompt) } == true
        let turn = correlated && snapshot.assistantTurns.count == before.assistantTurns.count + 1 ? snapshot.assistantTurns.last : nil
        let text = turn.map { copilotBody($0) } ?? ""
        let decision = policy.observe(at: Date().timeIntervalSince(started), text: text,
                                      completed: turn.flatMap { copilotCopyButton($0) } != nil,
                                      generating: snapshot.generating)
        if decision == "fail:placeholder" {
            throw BridgeFailure(description: "Copilot returned only loading/no correlated assistant text for 20 seconds; no placeholder was returned")
        }
        if decision == "capture", let turn = turn {
            let (method, reply, _) = try await captureCopilotReply(turn, app: app, deadline: deadline)
            // Re-read after Copy to reject a reply that changed during capture.
            let after = try copilotAXSnapshot(app: app, deadline: deadline)
            guard !after.generating, after.userTurns.count == snapshot.userTurns.count,
                  after.assistantTurns.count == snapshot.assistantTurns.count,
                  after.assistantTurns.last.map({ copilotBody($0) }) == text,
                  Date() < deadline else {
                throw BridgeFailure(description: "Copilot changed during capture; refusing an unverified reply")
            }
            fputs("Copilot capture source: \(method)\n", stderr)
            print(reply)
            return
        }
    }
    throw BridgeFailure(description: "Copilot did not finish a verifiable complete reply within \(Int(min(180, timeout))) seconds")
}

// Read-only capture diagnostic: never focuses an input or sends a prompt.
func inspectCurrentCopilot() async throws {
    guard let app = NSRunningApplication.runningApplications(withBundleIdentifier: m365CopilotBundleID).first else {
        throw BridgeFailure(description: "Copilot is not running")
    }
    let deadline = Date().addingTimeInterval(20)
    let snapshot = try copilotAXSnapshot(app: app, deadline: deadline)
    guard !snapshot.generating, let turn = snapshot.assistantTurns.last, copilotCopyButton(turn) != nil else {
        throw BridgeFailure(description: "No completed Copilot response found")
    }
    // Do not activate or alter window focus in this read-existing diagnostic.
    let clipboardBefore = saveClipboard(NSPasteboard.general)
    let (method, reply, copied) = try await captureCopilotReply(turn, app: app, deadline: deadline)
    let clipboardAfter = saveClipboard(NSPasteboard.general)
    let after = try copilotAXSnapshot(app: app, deadline: deadline)
    guard !after.generating, after.userTurns.count == snapshot.userTurns.count,
          after.assistantTurns.count == snapshot.assistantTurns.count,
          after.assistantTurns.last.map({ copilotBody($0) }) == copilotBody(turn) else {
        throw BridgeFailure(description: "Copilot changed during read-existing diagnostic")
    }
    let restored = clipboardBefore.count == clipboardAfter.count && zip(clipboardBefore, clipboardAfter).allSatisfy { a, b in
        a.count == b.count && zip(a, b).allSatisfy { x, y in x.0 == y.0 && x.1 == y.1 }
    }
    guard restored else { throw BridgeFailure(description: "Clipboard restoration verification failed") }
    let data = try JSONSerialization.data(withJSONObject: ["source": method, "reply": reply, "copied": copied ?? "", "clipboard_restored": restored,
        "user_turns": snapshot.userTurns.count, "assistant_turns": snapshot.assistantTurns.count,
        "ax_title": copilotBody(turn), "ax_fragments": copilotBodyNodes(turn).map { $0.text }], options: [.prettyPrinted, .sortedKeys])
    print(String(decoding: data, as: UTF8.self))
}

func run() async throws {
    let args = CommandLine.arguments
    if args.count == 2 && args[1] == "--copilot-policy-fixtures" {
        try runCopilotPolicyFixtures()
        return
    }
    if args.count == 2 && args[1] == "--copilot-read-existing" {
        try await inspectCurrentCopilot()
        return
    }
    guard args.count == 6 else {
        throw BridgeFailure(description: "Internal error: expected app ID, process, shortcut flag, prompt, and timeout")
    }
    let bundleID = args[1]
    let processName = args[2]
    let opensChatShortcut = args[3] == "yes"
    let prompt = args[4]
    let timeout = TimeInterval(args[5]) ?? 180

    if bundleID == m365CopilotBundleID {
        guard let app = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID).first else {
            throw BridgeFailure(description: "Copilot is not running")
        }
        try await askM365Copilot(app: app, prompt: prompt, timeout: timeout)
        return
    }

    guard await waitForPermission(
        { CGPreflightPostEventAccess() },
        request: { CGRequestPostEventAccess() }
    ) else {
        throw BridgeFailure(description: "macOS blocked keyboard/mouse control. Enable Accessibility for the app running this command in System Settings > Privacy & Security > Accessibility.")
    }
    guard await waitForPermission(
        { CGPreflightScreenCaptureAccess() },
        request: { CGRequestScreenCaptureAccess() }
    ) else {
        throw BridgeFailure(description: "macOS blocked reading the app window. Enable Screen Recording for the app running this command in System Settings > Privacy & Security > Screen Recording.")
    }

    guard let app = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID).first,
          app.activate(options: [.activateAllWindows]) else {
        throw BridgeFailure(description: "Could not activate \(processName)")
    }
    try await Task.sleep(for: .seconds(1))

    let (_, frame) = try await captureWindow(bundleID: bundleID)
    if opensChatShortcut {
        try postKey(34, flags: [.maskCommand, .maskControl])
        try await Task.sleep(for: .seconds(1))
    } else {
        try postClick(CGPoint(x: frame.midX, y: frame.maxY - min(72, frame.height * 0.1)))
        try await Task.sleep(for: .milliseconds(300))
    }
    let baseline = try await currentText(bundleID: bundleID)

    let pasteboard = NSPasteboard.general
    let savedClipboard = saveClipboard(pasteboard)
    pasteboard.clearContents()
    guard pasteboard.setString(prompt, forType: .string) else {
        restoreClipboard(pasteboard, savedItems: savedClipboard)
        throw BridgeFailure(description: "Could not place the prompt on the macOS clipboard")
    }
    do {
        try postKey(9, flags: [.maskCommand])
    } catch {
        restoreClipboard(pasteboard, savedItems: savedClipboard)
        throw error
    }
    try await Task.sleep(for: .milliseconds(300))
    restoreClipboard(pasteboard, savedItems: savedClipboard)
    try postKey(36)
    try await Task.sleep(for: .seconds(2))

    let deadline = Date().addingTimeInterval(timeout)
    var previous = baseline
    var lastChange = Date()
    var response: [String] = []
    let baselineCounts = baseline.reduce(into: [String: Int]()) { counts, line in
        counts[line, default: 0] += 1
    }
    while Date() < deadline {
        try await Task.sleep(for: .seconds(2))
        let visibleLines = try await currentText(bundleID: bundleID)
        var occurrences: [String: Int] = [:]
        let changedLines = visibleLines.filter { line in
            occurrences[line, default: 0] += 1
            let isNewOccurrence = occurrences[line, default: 0] > baselineCounts[line, default: 0]
            return isNewOccurrence &&
                !line.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
                line.trimmingCharacters(in: .whitespacesAndNewlines) != prompt.trimmingCharacters(in: .whitespacesAndNewlines) &&
                (prompt.count < 8 || !line.localizedCaseInsensitiveContains(prompt))
        }
        if visibleLines != previous {
            previous = visibleLines
            lastChange = Date()
            response = changedLines
        }
        if !response.isEmpty && Date().timeIntervalSince(lastChange) >= 8 {
            let result = response.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
            if !result.isEmpty {
                print(result)
                return
            }
        }
    }
    throw BridgeFailure(description: "Timed out waiting for readable reply text in \(processName)")
}

Task {
    do {
        try await run()
        exit(EXIT_SUCCESS)
    } catch {
        fputs("\(error)\n", stderr)
        exit(EXIT_FAILURE)
    }
}
dispatchMain()