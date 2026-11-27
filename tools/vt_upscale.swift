import Foundation
import VideoToolbox
import Darwin

func emit(_ value: [String: Any]) {
    let data = try! JSONSerialization.data(withJSONObject: value, options: [.sortedKeys])
    print(String(data: data, encoding: .utf8)!)
}
func attributes(_ values: [String: Any]) -> [String: Any] {
    var result: [String: Any] = [:]
    for (key, value) in values {
        if let numbers = value as? [NSNumber] { result[key] = numbers.map { $0.intValue } }
        else if let number = value as? NSNumber { result[key] = number.intValue }
        else if value is NSDictionary { result[key] = [String: Any]() }
        else { result[key] = String(describing: type(of: value)) }
    }
    return result
}
let args = Array(CommandLine.arguments.dropFirst())
guard args.count == 4, args[0] == "--probe", let w = Int(args[1]), let h = Int(args[2]), let factor = Int(args[3]),
      w >= 64, w <= 1920, h >= 64, h <= 1080, w % 2 == 0, h % 2 == 0, (factor == 2 || factor == 4) else {
    emit(["status": "error", "message": "Probe requires even 64..1920 x 64..1080 video input and factor 2 or 4"])
    exit(1)
}
var report: [String: Any] = ["schema": "studio.vt-upscale-probe/1", "status": "probe-only",
    "size": [w, h], "factor": factor, "output_size": [w * factor, h * factor],
    "input_type": "video", "quality": "normal", "revision": 1,
    "native_processing": false, "downloads_requested": false,
    "model_asset_revision": NSNull(), "model_download_bytes": NSNull(),
    "os_build": ProcessInfo.processInfo.operatingSystemVersionString]
if #available(macOS 26.0, *) {
    let supported = VTSuperResolutionScalerConfiguration.isSupported
    let scales = VTSuperResolutionScalerConfiguration.supportedScaleFactors
    let revisions = Array(VTSuperResolutionScalerConfiguration.supportedRevisions)
    report["processor_supported"] = supported
    report["supported_scales"] = scales
    report["supported_revisions"] = revisions
    let config = VTSuperResolutionScalerConfiguration(frameWidth: w, frameHeight: h, scaleFactor: factor,
        inputType: .video, usePrecomputedFlow: false, qualityPrioritization: .normal, revision: .revision1)
    report["configuration_created"] = config != nil
    report["configuration_refusal"] = config != nil ? NSNull() : (!scales.contains(factor) ? "unsupported-scale" : "configuration-unavailable") as Any
    if let config = config {
        let state: String
        switch config.configurationModelStatus {
        case .downloadRequired: state = "download-required"
        case .downloading: state = "downloading"
        case .ready: state = "ready"
        @unknown default: state = "unknown"
        }
        report["model_status"] = state
        report["model_status_raw"] = config.configurationModelStatus.rawValue
        report["model_fraction_available"] = config.configurationModelPercentageAvailable
        report["model_ready"] = supported && state == "ready" && scales.contains(factor) && revisions.contains(1)
        report["supported_pixel_formats"] = config.supportedPixelFormats
        report["source_attributes"] = attributes(config.sourcePixelBufferAttributes.mapValues { $0 as Any })
        report["destination_attributes"] = attributes(config.destinationPixelBufferAttributes.mapValues { $0 as Any })
    } else {
        report["model_status"] = "not-probed"
        report["model_ready"] = false
    }
} else {
    report["status"] = "unavailable"
    report["processor_supported"] = false
    report["configuration_created"] = false
    report["model_ready"] = false
    report["model_status"] = "not-probed"
    report["reason"] = "Requires macOS 26+"
}
emit(report)
