import AVFoundation
import CoreImage
import CoreImage.CIFilterBuiltins
import Darwin
import Metal

struct Refusal: Error, CustomStringConvertible {
    let description: String
    init(_ message: String) { description = message }
}

func run() throws -> [String: Any] {
    let started = ProcessInfo.processInfo.systemUptime
    let args = CommandLine.arguments
    let layered = args.count == 9 && args[8] == "bench-text"
    guard args.count == 8 || layered, let w = Int(args[4]), let h = Int(args[5]),
          let fps = Int32(args[6]), let frames = Int(args[7]),
          w >= 64, h >= 64, w % 2 == 0, h % 2 == 0,
          max(w, h) <= (layered ? 1920 : 960),
          w * h <= (layered ? 2_073_600 : 518_400),
          fps > 0, fps <= 60, frames > 0, frames <= 300,
          ["metal", "cpu"].contains(args[3]) else { throw Refusal("Invalid preview profile") }
    func peakRSS() throws -> Int {
        var usage = rusage()
        guard getrusage(RUSAGE_SELF, &usage) == 0, usage.ru_maxrss > 0 else {
            throw Refusal("Could not measure helper peak RSS")
        }
        guard !layered || usage.ru_maxrss <= 2 * 1024 * 1024 * 1024 else {
            throw Refusal("Benchmark exceeded the 2 GiB helper RSS ceiling")
        }
        return usage.ru_maxrss
    }
    let options: [CIContextOption: Any] = [
        .workingColorSpace: NSNull(), .outputColorSpace: NSNull(),
        .workingFormat: NSNumber(value: CIFormat.RGBAh.rawValue),
        .cacheIntermediates: false
    ]
    let context: CIContext
    var deviceName = "Core Image software"
    if args[3] == "metal" {
        guard let device = MTLCreateSystemDefaultDevice() else { throw Refusal("Metal device unavailable") }
        deviceName = device.name
        context = CIContext(mtlDevice: device, options: options)
    } else {
        context = CIContext(options: options.merging([.useSoftwareRenderer: true]) { _, new in new })
    }
    let asset = AVURLAsset(url: URL(fileURLWithPath: args[1]))
    guard let track = asset.tracks(withMediaType: .video).first else { throw Refusal("No video track") }
    let attrs: [String: Any] = [
        kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
        kCVPixelBufferWidthKey as String: w, kCVPixelBufferHeightKey as String: h,
        kCVPixelBufferIOSurfacePropertiesKey as String: [:],
        kCVPixelBufferMetalCompatibilityKey as String: true
    ]
    let reader = try AVAssetReader(asset: asset)
    let source = AVAssetReaderTrackOutput(track: track, outputSettings: attrs)
    source.alwaysCopiesSampleData = false
    guard reader.canAdd(source) else { throw Refusal("Reader cannot deliver BGRA video") }
    reader.add(source)
    let writer = try AVAssetWriter(outputURL: URL(fileURLWithPath: args[2]), fileType: .mov)
    let input = AVAssetWriterInput(mediaType: .video, outputSettings: [
        AVVideoCodecKey: AVVideoCodecType.h264, AVVideoWidthKey: w, AVVideoHeightKey: h,
        AVVideoCompressionPropertiesKey: [AVVideoAverageBitRateKey: 4_000_000,
                                          AVVideoAllowFrameReorderingKey: false]
    ])
    let adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: input, sourcePixelBufferAttributes: attrs)
    guard writer.canAdd(input) else { throw Refusal("Writer cannot encode this profile") }
    writer.add(input)
    guard reader.startReading(), writer.startWriting() else {
        throw Refusal("Could not start video reader/writer: \(String(describing: reader.error ?? writer.error))")
    }
    writer.startSession(atSourceTime: .zero)
    defer {
        if reader.status == .reading { reader.cancelReading() }
        if writer.status == .writing { writer.cancelWriting() }
    }
    guard let pool = adaptor.pixelBufferPool else { throw Refusal("Encoder did not provide a buffer pool") }
    let bound = CGRect(x: 0, y: 0, width: w, height: h)
    let inset = bound.insetBy(dx: CGFloat(w / 4), dy: CGFloat(h / 4))
    let overlay = CIImage(color: CIColor(red: 0.25, green: 0.75, blue: 0.5, alpha: 0.5)).cropped(to: inset)
    var text: CIImage?
    if layered {
        let generator = CIFilter.textImageGenerator()
        generator.text = "STUDIO"
        generator.fontName = "Helvetica"
        generator.fontSize = Float(min(w, h)) * 0.09
        guard let glyphs = generator.outputImage, !glyphs.extent.isEmpty else {
            throw Refusal("Could not generate the benchmark title")
        }
        text = glyphs.transformed(by: CGAffineTransform(
            translationX: inset.midX - glyphs.extent.midX,
            y: inset.midY - glyphs.extent.midY))
    }
    let cap = [kCVPixelBufferPoolAllocationThresholdKey as String: 8] as CFDictionary
    let loopStarted = ProcessInfo.processInfo.systemUptime
    var times = [Double]()
    var surfaceInputs = 0
    for frame in 0..<frames {
        try autoreleasepool {
            let frameStart = ProcessInfo.processInfo.systemUptime
            guard let sample = source.copyNextSampleBuffer(), let pixel = CMSampleBufferGetImageBuffer(sample),
                  CVPixelBufferGetWidth(pixel) == w, CVPixelBufferGetHeight(pixel) == h else {
                throw Refusal("Missing or incompatible input frame \(frame)")
            }
            let pts = CMTime(value: Int64(frame), timescale: fps)
            guard CMTimeCompare(CMSampleBufferGetPresentationTimeStamp(sample), pts) == 0 else {
                throw Refusal("Input frame timestamp disagrees with the preview grid")
            }
            if CVPixelBufferGetIOSurface(pixel) != nil { surfaceInputs += 1 }
            let background = CIImage(cvPixelBuffer: pixel, options: [.colorSpace: NSNull()])
            let base = overlay.composited(over: background)
            let picture = text?.composited(over: base) ?? base
            var dst: CVPixelBuffer?
            let deadline = frameStart + 4
            while true {
                guard ProcessInfo.processInfo.systemUptime < deadline, writer.status == .writing else {
                    throw Refusal("Encoder stalled or failed: \(String(describing: writer.error))")
                }
                if input.isReadyForMoreMediaData {
                    let result = CVPixelBufferPoolCreatePixelBufferWithAuxAttributes(nil, pool, cap, &dst)
                    if result == kCVReturnSuccess { break }
                    guard result == kCVReturnWouldExceedAllocationThreshold else {
                        throw Refusal("Encoder pool allocation failed (\(result))")
                    }
                }
                Thread.sleep(forTimeInterval: 0.002)
            }
            guard let dest = dst, CVPixelBufferGetIOSurface(dest) != nil else { throw Refusal("Output IOSurface unavailable") }
            context.render(picture, to: dest, bounds: bound, colorSpace: nil)
            guard adaptor.append(dest, withPresentationTime: pts) else {
                throw Refusal("Encoder refused frame \(frame): \(String(describing: writer.error))")
            }
            times.append((ProcessInfo.processInfo.systemUptime - frameStart) * 1000)
            if layered { _ = try peakRSS() }
        }
    }
    guard source.copyNextSampleBuffer() == nil, reader.status == .completed else { throw Refusal("Unexpected input length or decoder failure") }
    writer.endSession(atSourceTime: CMTime(value: Int64(frames), timescale: fps))
    input.markAsFinished()
    let finished = DispatchSemaphore(value: 0)
    writer.finishWriting { finished.signal() }
    guard finished.wait(timeout: .now() + 8) == .success, writer.status == .completed else {
        throw Refusal("Could not finish preview: \(String(describing: writer.error))")
    }
    let ordered = times.sorted()
    func percentile(_ q: Double) -> Double { ordered[max(0, Int(ceil(q * Double(ordered.count))) - 1)] }
    let finishedAt = ProcessInfo.processInfo.systemUptime
    return ["backend": args[3], "device": deviceName, "frames": frames, "input_iosurfaces": surfaceInputs,
            "output_pool_limit": 8, "first_frame_ms": times[0], "frame_p50_ms": percentile(0.5),
            "frame_p95_ms": percentile(0.95), "seconds": finishedAt - loopStarted,
            "total_seconds": finishedAt - started, "total_fps": Double(frames) / (finishedAt - started),
            "peak_rss_bytes": try peakRSS(), "profile": layered ? "bench-text" : "two-plane"]
}

do {
    let result = try run()
    print(String(decoding: try JSONSerialization.data(withJSONObject: result), as: UTF8.self))
} catch {
    FileHandle.standardError.write(Data("\(error)\n".utf8))
    exit(1)
}
