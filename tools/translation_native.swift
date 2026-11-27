import Foundation
import Translation
import Dispatch
import Darwin

func emit(_ value: [String: Any]) {
    let data = try! JSONSerialization.data(withJSONObject: value, options: [.sortedKeys])
    print(String(data: data, encoding: .utf8)!)
}
@available(macOS 26.4, *)
func run(_ sourceID: String, _ targetID: String, _ exercise: Bool, _ captions: [String]? = nil) async -> [String: Any] {
    let source = Locale.Language(identifier: sourceID)
    let target = Locale.Language(identifier: targetID)
    let availability = LanguageAvailability(preferredStrategy: .lowLatency)
    let current = await availability.status(from: source, to: target)
    let state: String
    switch current {
    case .installed: state = "installed"
    case .supported: state = "supported-not-installed"
    case .unsupported: state = "unsupported"
    @unknown default: state = "unknown"
    }
    var value: [String: Any] = ["schema": "studio.translation-probe/1", "status": "probe-only",
        "source": sourceID, "target": targetID, "strategy": "lowLatency", "pair_status": state,
        "exercise_requested": exercise, "session_created": false, "translation_performed": false,
        "downloads_requested": false, "generated_needs_review": true,
        "os_build": ProcessInfo.processInfo.operatingSystemVersionString]
    guard exercise else { return value }
    guard current == .installed else {
        value["status"] = "exercise-blocked"; value["reason"] = "pair-not-installed"; return value
    }
    let session = TranslationSession(installedSource: source, target: target, preferredStrategy: .lowLatency)
    value["session_created"] = true
    defer { session.cancel() }
    value["session_can_request_downloads"] = session.canRequestDownloads
    guard !session.canRequestDownloads else {
        value["status"] = "exercise-blocked"; value["reason"] = "unexpected-download-capability"; return value
    }
    let ready = await session.isReady
    value["session_ready"] = ready
    guard ready else {
        value["status"] = "exercise-blocked"; value["reason"] = "session-not-ready"; return value
    }
    do {
        if let captions {
            var output: [String] = []
            for text in captions {
                let response = try await session.translate(text)
                guard !response.targetText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                      response.targetText.utf8.count <= 4096 else {
                    value["status"] = "exercise-failed"; value["reason"] = "invalid-caption-output"; return value
                }
                output.append(response.targetText)
            }
            value["status"] = "headless-captions-pass"
            value["translation_performed"] = true
            value["translated_captions"] = output
            return value
        }
        let response = try await session.translate("Hello.")
        guard !response.targetText.isEmpty, response.targetText.utf8.count <= 4096 else {
            value["status"] = "exercise-failed"; value["reason"] = "invalid-sample-output"; return value
        }
        value["status"] = "headless-sample-pass"
        value["translation_performed"] = true
        value["sample_text"] = "Hello."
        value["translated_sample"] = response.targetText
        value["response_source"] = response.sourceLanguage.minimalIdentifier
        value["response_target"] = response.targetLanguage.minimalIdentifier
    } catch {
        value["status"] = "exercise-failed"
        value["reason"] = "installed-session-error"
        value["native_error"] = String(describing: error)
    }
    return value
}
let args = Array(CommandLine.arguments.dropFirst())
let isCaption = args.first == "--captions"
var captions: [String]? = nil
if isCaption {
    do {
        guard args.count == 4 else { throw CocoaError(.fileReadCorruptFile) }
        let f = try FileHandle(forReadingFrom: URL(fileURLWithPath: args[3]))
        defer { try? f.close() }
        let bytes = try f.read(upToCount: 16385) ?? Data()
        guard bytes.count <= 16384, let text = try JSONSerialization.jsonObject(with: bytes) as? [String],
              (1...12).contains(text.count), text.allSatisfy({ !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && $0.utf8.count <= 768 })
        else { throw CocoaError(.fileReadCorruptFile) }
        captions = text
    } catch {
        emit(["status": "error", "message": "Invalid bounded caption request"]); exit(1)
    }
}
let pattern = "^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8}){0,3}$"
guard (args.count == 3 || args.count == 4), (args[0] == "--probe" || isCaption),
      args[1].range(of: pattern, options: .regularExpression) != nil,
      args[2].range(of: pattern, options: .regularExpression) != nil,
      args[1].lowercased() != args[2].lowercased(),
      (isCaption || args.count == 3 || args[3] == "--exercise" && args[1].lowercased().split(separator: "-").first == "en") else {
    emit(["status": "error", "message": "Explicit distinct language tags required; sample exercise needs English source"]); exit(1)
}
if #available(macOS 26.4, *) {
    Task {
        emit(await run(args[1], args[2], args.count == 4, captions))
        exit(0)
    }
    dispatchMain()
} else {
    emit(["schema": "studio.translation-probe/1", "status": "unavailable", "source": args[1], "target": args[2],
          "strategy": "lowLatency", "pair_status": "not-probed", "exercise_requested": args.count == 4,
          "session_created": false, "translation_performed": false, "downloads_requested": false,
          "generated_needs_review": true, "reason": "Requires macOS 26.4+ for the pinned low-latency strategy"])
}
