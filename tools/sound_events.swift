import Foundation
import SoundAnalysis
import AVFAudio
import CoreMedia
import Darwin

func emit(_ value: [String: Any]) {
    if let data = try? JSONSerialization.data(withJSONObject: value, options: [.sortedKeys]) {
        FileHandle.standardOutput.write(data); FileHandle.standardOutput.write(Data([10]))
    }
}
func peakRSS() -> Int64 {
    var usage = rusage(); getrusage(RUSAGE_SELF, &usage)
    return Int64(usage.ru_maxrss) // Darwin reports bytes.
}
func exact(_ time: CMTime) -> [String: Any] { return ["value": time.value, "timescale": time.timescale] }
final class Observer: NSObject, SNResultsObserving {
    var rows: [[String: Any]] = []
    var failure: String? = nil
    let done = DispatchSemaphore(value: 0)
    let lock = NSLock()
    let labels: Set<String>
    init(_ labels: Set<String>) { self.labels = labels }
    func request(_ request: SNRequest, didProduce result: SNResult) {
        guard let result = result as? SNClassificationResult else { return }
        lock.lock(); defer { lock.unlock() }
        if rows.count >= 2000 { failure = "result limit exceeded"; return }
        let top = result.classifications.prefix(3).map { ["label": $0.identifier, "score": $0.confidence] as [String: Any] }
        let scores = result.classifications.filter { labels.contains($0.identifier) }.map { ["label": $0.identifier, "score": $0.confidence] as [String: Any] }
        rows.append(["start": exact(result.timeRange.start), "duration": exact(result.timeRange.duration), "top": top, "scores": scores])
    }
    func request(_ request: SNRequest, didFailWithError error: Error) { lock.lock(); failure = error.localizedDescription; lock.unlock(); done.signal() }
    func requestDidComplete(_ request: SNRequest) { done.signal() }
}

do {
    guard #available(macOS 12.0, *) else { throw NSError(domain: "studio", code: 1, userInfo: [NSLocalizedDescriptionKey: "macOS 12+ required"]) }
    let request = try SNClassifySoundRequest(classifierIdentifier: .version1)
    request.overlapFactor = 0.5
    let wanted: Set<String> = ["speech", "laughter", "clapping", "applause", "music", "door_slam"]
    let selected = Set(request.knownClassifications).intersection(wanted)
    var metadata: [String: Any] = ["classifier": "SNClassifierIdentifier.version1",
        "curated_labels": selected.sorted(), "window_s": CMTimeGetSeconds(request.windowDuration), "overlap": request.overlapFactor,
        "os_build": ProcessInfo.processInfo.operatingSystemVersionString, "physical_memory_bytes": ProcessInfo.processInfo.physicalMemory,
        "application_buffer_frames": 4096, "model_asset_revision": NSNull()]
    if CommandLine.arguments.dropFirst().first == "--probe" { metadata["labels"] = request.knownClassifications.sorted(); emit(["status": "available-request", "metadata": metadata]); exit(0) }
    guard CommandLine.arguments.count == 2 else { throw NSError(domain: "studio", code: 2, userInfo: [NSLocalizedDescriptionKey: "usage: sound_events canonical.wav | --probe"]) }
    let file = try AVAudioFile(forReading: URL(fileURLWithPath: CommandLine.arguments[1]))
    guard file.processingFormat.sampleRate == 48000 && file.processingFormat.channelCount == 1 else { throw NSError(domain: "studio", code: 3, userInfo: [NSLocalizedDescriptionKey: "expected 48 kHz mono PCM"]) }
    guard file.length > 0 && file.length <= 48000 * 300 else { throw NSError(domain: "studio", code: 4, userInfo: [NSLocalizedDescriptionKey: "expected 0 < duration <=300 seconds"]) }
    func analyze(_ start: AVAudioFramePosition, _ count: AVAudioFramePosition, _ alignment: String) throws -> [[String: Any]] {
        let localRequest = try SNClassifySoundRequest(classifierIdentifier: .version1)
        localRequest.windowDuration = request.windowDuration; localRequest.overlapFactor = request.overlapFactor
        let analyzer = SNAudioStreamAnalyzer(format: file.processingFormat)
        let observer = Observer(selected); try analyzer.add(localRequest, withObserver: observer)
        guard let buffer = AVAudioPCMBuffer(pcmFormat: file.processingFormat, frameCapacity: 4096) else { fatalError("PCM allocation failed") }
        file.framePosition = start
        var position: AVAudioFramePosition = 0
        while position < count {
            try file.read(into: buffer, frameCount: AVAudioFrameCount(min(4096, count-position)))
            guard buffer.frameLength > 0 else { break }
            analyzer.analyze(buffer, atAudioFramePosition: position)
            position += AVAudioFramePosition(buffer.frameLength)
            if peakRSS() > 2 * 1024 * 1024 * 1024 { throw NSError(domain: "studio", code: 5, userInfo: [NSLocalizedDescriptionKey: "native memory budget exceeded"]) }
        }
        analyzer.completeAnalysis()
        if observer.done.wait(timeout: .now()+30) == .timedOut { throw NSError(domain: "studio", code: 6, userInfo: [NSLocalizedDescriptionKey: "native finalization timed out"]) }
        if let failure = observer.failure { throw NSError(domain: "studio", code: 7, userInfo: [NSLocalizedDescriptionKey: failure]) }
        return observer.rows.map { original in
            var row = original; row["input_start_frame"] = start; row["alignment"] = alignment
            row["overlapping"] = alignment == "span_end"; return row
        }
    }
    var rows = try analyze(0, file.length, "grid")
    let windowFrames = AVAudioFramePosition((CMTimeGetSeconds(request.windowDuration)*48000).rounded())
    let lastEnd = rows.map { row -> Double in
        let a = row["start"] as! [String: Any]; let b = row["duration"] as! [String: Any]
        return Double(a["value"] as! Int64)/Double(a["timescale"] as! Int32) + Double(b["value"] as! Int64)/Double(b["timescale"] as! Int32)
    }.max() ?? 0
    if windowFrames > 0 && file.length >= windowFrames && Double(file.length)/48000-lastEnd > 1.0/48000 {
        rows += try analyze(file.length-windowFrames, windowFrames, "span_end")
    }
    metadata["peak_rss_bytes"] = peakRSS(); metadata["sample_rate"] = 48000; metadata["input_frames"] = file.length
    emit(["status": "ok", "metadata": metadata, "windows": rows])
} catch {
    emit(["status": "error", "message": error.localizedDescription]); exit(1)
}
