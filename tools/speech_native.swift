import Foundation
import Speech
import AVFAudio
import CoreMedia
import Darwin
import Dispatch

func emit(_ value: [String: Any]) {
    if let data = try? JSONSerialization.data(withJSONObject: value, options: [.sortedKeys]) {
        FileHandle.standardOutput.write(data); FileHandle.standardOutput.write(Data([10]))
    }
}
func failure(_ message: String) -> NSError { NSError(domain:"studio.speech",code:1,userInfo:[NSLocalizedDescriptionKey:message]) }
func exact(_ time: CMTime) -> [String: Any] { ["value":time.value,"timescale":time.timescale] }
func peakRSS() -> Int64 { var r=rusage();getrusage(RUSAGE_SELF,&r);return Int64(r.ru_maxrss) }

// Locale inventory is deliberately not an input: readiness is per module.
func configuration(_ installed: Set<String>, pinned: String? = nil) -> String? {
    if let pinned = pinned { return installed.contains(pinned) ? pinned : nil }
    return ["time-confidence", "time", "plain", "confidence"].first { installed.contains($0) }
}

@available(macOS 26.0, *)
func main() async throws {
    let args=Array(CommandLine.arguments.dropFirst())
    if args.first == "--selftest-selection" {
        let ids = ["plain", "time", "confidence", "time-confidence"]
        let expected: [String?] = [nil,"plain","time","time","confidence","plain","time","time",
                                  "time-confidence","time-confidence","time-confidence","time-confidence",
                                  "time-confidence","time-confidence","time-confidence","time-confidence"]
        for mask in 0..<16 {
            let installed = Set(ids.enumerated().filter { mask & (1 << $0.offset) != 0 }.map { $0.element })
            guard configuration(installed) == expected[mask] else { throw failure("Configuration policy fixture failed") }
        }
        guard configuration(["time", "time-confidence"], pinned:"time") == "time",
              configuration(["time-confidence"], pinned:"time") == nil else { throw failure("Pinned selection fixture failed") }
        emit(["status":"fixture-policy","cases":18,"native_inference":false]);return
    }
    guard args.count >= 2 else { throw failure("usage: speech_native --probe LOCALE | canonical.wav LOCALE [--words]") }
    let requested=args[1]
    let available=SpeechTranscriber.isAvailable
    let supported=available ? await SpeechTranscriber.supportedLocales : []
    let installed=available ? await SpeechTranscriber.installedLocales : []
    let selected=available && requested != "auto" ? await SpeechTranscriber.supportedLocale(equivalentTo:Locale(identifier:requested)) : nil
    var metadata: [String:Any]=["api_available":available,"requested_locale":requested,
        "supported_locales":supported.map{$0.identifier}.sorted(),"installed_locales":installed.map{$0.identifier}.sorted(),
        "resolved_locale":selected?.identifier as Any? ?? NSNull(),"asset_status":"unsupported",
        "executable_identity":URL(fileURLWithPath:CommandLine.arguments[0]).standardizedFileURL.path,
        "os_build":ProcessInfo.processInfo.operatingSystemVersionString,"request":"SpeechTranscriber/final/audioTimeRange",
        "model_asset_revision":NSNull(),"peak_rss_bytes":peakRSS(),"transport":"SpeechAnalyzer.analyzeSequence(from: AVAudioFile)","buffering":"SDK-managed; no custom AnalyzerInput stream"]
    var transcriber: SpeechTranscriber? = nil
    let specs: [(String, Set<SpeechTranscriber.ResultAttributeOption>, [String])] = [
        ("plain", [], []), ("time", [.audioTimeRange], ["audioTimeRange"]),
        ("confidence", [.transcriptionConfidence], ["transcriptionConfidence"]),
        ("time-confidence", [.audioTimeRange,.transcriptionConfidence], ["audioTimeRange","transcriptionConfidence"])]
    var matrix: [[String:Any]] = specs.map { ["configuration":$0.0,"requested_attributes":$0.2,"asset_status":"not-probed-no-supported-locale"] }
    var modules: [String:SpeechTranscriber] = [:]
    var installedConfigurations: Set<String> = []
    if let locale=selected {
        metadata["locale_listed_installed"] = installed.contains { $0.identifier.replacingOccurrences(of:"_",with:"-").lowercased() == locale.identifier.replacingOccurrences(of:"_",with:"-").lowercased() }
        func refresh() async {
        matrix=[]
        for (id,attributes,names) in specs {
            let module=SpeechTranscriber(locale:locale,transcriptionOptions:[],reportingOptions:[],attributeOptions:attributes)
            let status=await AssetInventory.status(forModules:[module])
            let description: String
            switch status {
                case .installed:description="installed";installedConfigurations.insert(id)
                case .supported:description="supported-not-installed"
                case .downloading:description="downloading"
                default:description="unsupported"
            }
            modules[id]=module
            matrix.append(["configuration":id,"requested_attributes":names,"asset_status":description])
        }
        }
        await refresh()
        if args[0] == "--install-assets" {
            metadata["before_configurations"]=matrix
            let started=Date()
            do {
                guard let module=modules["time-confidence"] else { throw failure("Missing requested module") }
                if let request=try await AssetInventory.assetInstallationRequest(supporting:[module]) {
                    try await request.downloadAndInstall()
                }
            } catch { metadata["installation_error"]=String(describing:error) }
            installedConfigurations=[]
            await refresh()
            metadata["installation_seconds"]=Date().timeIntervalSince(started)
        }
    }
    metadata["configurations"]=matrix
    var pinned: String? = nil
    if let i=args.firstIndex(of:"--configuration") {
        guard i+1 < args.count else { throw failure("Missing pinned configuration") };pinned=args[i+1]
    }
    let chosen=configuration(installedConfigurations,pinned:pinned)
    if pinned != nil && chosen == nil { throw failure("Pinned Apple configuration is no longer installed; re-probe. No installation requested") }
    metadata["selected_configuration"]=chosen as Any? ?? NSNull()
    let names=specs.first { $0.0 == chosen }?.2 ?? []
    metadata["requested_attributes"]=names
    metadata["missing_attributes"]=["audioTimeRange","transcriptionConfidence"].filter { !names.contains($0) }
    metadata["word_time_ranges"]=names.contains("audioTimeRange")
    if let chosen=chosen,let module=modules[chosen] {
        transcriber=module;metadata["asset_status"]="installed"
        if let format=await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith:[module]) {
            metadata["sample_rate"]=format.sampleRate;metadata["channels"]=format.channelCount
        }
    } else if selected != nil { metadata["asset_status"]="no-installed-configuration" }
    metadata["ready"]=transcriber != nil && metadata["sample_rate"] != nil && (metadata["channels"] as? AVAudioChannelCount) == 1
    metadata["word_ready"]=(metadata["ready"] as? Bool == true) && names.contains("audioTimeRange")
    metadata["inventory_note"]="installed_locales describes locale inventory; configurations report actual module readiness. Phrase ranges exist without word attributes."
    if args[0] == "--install-assets" { emit(["status":"installation-attempt","metadata":metadata]);return }
    if args[0] == "--probe" { emit(["status":"probe-only","metadata":metadata]);return }
    guard let module=transcriber,let sr=metadata["sample_rate"] as? Double,
          let channels=metadata["channels"] as? AVAudioChannelCount,channels == 1 else { throw failure("Installed compatible Apple speech assets unavailable; run the installed-only probe") }
    let file=try AVAudioFile(forReading:URL(fileURLWithPath:args[0]))
    guard file.processingFormat.sampleRate == sr && file.processingFormat.channelCount == channels else { throw failure("PCM format differs from the preflight") }
    guard file.length > 0 && Double(file.length)/sr <= 300 else { throw failure("Apple speech profile requires 0 < audio <=300 seconds; split explicitly") }
    let analyzer=SpeechAnalyzer(modules:[module],options:.init(priority:.userInitiated,modelRetention:.whileInUse))
    let words=args.contains("--words")
    if words && !names.contains("audioTimeRange") { throw failure("Installed configuration is phrase-only; no installed configuration provides word time ranges. Use phrase mode or explicitly run transcribe --install-assets --language LOCALE; nothing installed/reserved") }
    let results=Task { () throws -> [[String:Any]] in
        var rows: [[String:Any]]=[]
        for try await result in module.results {
            if !result.isFinal { continue }
            if words {
                for run in result.text.runs {
                    let text=String(result.text[run.range].characters).trimmingCharacters(in:.whitespacesAndNewlines)
                    if text.isEmpty { continue }
                    guard let range=run.audioTimeRange else { throw failure("Native word/run time range missing; no fabricated alignment") }
                    rows.append(["text":text,"start":exact(range.start),"duration":exact(range.duration),
                                 "native_confidence":run.transcriptionConfidence as Any? ?? NSNull(),"alignment":"native-attributed-run"])
                }
            } else {
                rows.append(["text":String(result.text.characters),"start":exact(result.range.start),"duration":exact(result.range.duration),
                             "native_confidence":NSNull(),"alignment":"native-phrase"])
            }
            if rows.count > 30000 { throw failure("Native speech result limit exceeded") }
            if peakRSS() > 2*1024*1024*1024 { throw failure("Native speech memory budget exceeded") }
        }
        return rows
    }
    do {
        let last=try await analyzer.analyzeSequence(from:file)
        try await analyzer.finalizeAndFinish(through:last ?? CMTime(value:file.length,timescale:Int32(sr)))
        let rows=try await results.value
        await analyzer.cancelAndFinishNow()
        await SpeechModels.endRetention()
        metadata["peak_rss_bytes"]=peakRSS();metadata["input_frames"]=file.length
        metadata["release"]="whileInUse + cancelAndFinish + endRetention requested; system release not measured"
        emit(["status":"ok","metadata":metadata,"segments":rows])
    } catch {
        results.cancel();await analyzer.cancelAndFinishNow();await SpeechModels.endRetention();throw error
    }
}
Task {
    do {
        if #available(macOS 26.0, *) { try await main() }
        else { throw failure("SpeechTranscriber requires macOS 26 or newer; nothing installed") }
        exit(0)
    } catch { emit(["status":"error","message":error.localizedDescription]);exit(1) }
}
dispatchMain()
