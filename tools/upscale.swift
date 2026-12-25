// 4x video super-resolution with Apple's on-device model: raw RGBA half frames in on stdin, out on stdout.
import CoreMedia
import CoreVideo
import Foundation
import VideoToolbox

func fail(_ message: String) -> Never {
    FileHandle.standardError.write((message + "\n").data(using: .utf8)!)
    exit(1)
}
let args = CommandLine.arguments
guard args.count == 3, let w = Int(args[1]), let h = Int(args[2]) else { fail("usage: upscale WIDTH HEIGHT") }

func buffer(_ w: Int, _ h: Int, _ attributes: [String: Any]) -> CVPixelBuffer {
    var attrs = attributes
    attrs[kCVPixelBufferIOSurfacePropertiesKey as String] = [String: Any]()
    var made: CVPixelBuffer?
    guard CVPixelBufferCreate(kCFAllocatorDefault, w, h, kCVPixelFormatType_64RGBAHalf, attrs as CFDictionary, &made) == kCVReturnSuccess, let b = made
    else { fail("Not enough memory for a frame") }
    CVBufferSetAttachment(b, kCVImageBufferColorPrimariesKey, kCVImageBufferColorPrimaries_ITU_R_709_2, .shouldPropagate)
    CVBufferSetAttachment(b, kCVImageBufferTransferFunctionKey, kCVImageBufferTransferFunction_ITU_R_709_2, .shouldPropagate)
    return b
}
func readFrame(_ b: CVPixelBuffer) -> Bool {
    CVPixelBufferLockBaseAddress(b, [])
    defer { CVPixelBufferUnlockBaseAddress(b, []) }
    let base = CVPixelBufferGetBaseAddress(b)!, stride = CVPixelBufferGetBytesPerRow(b)
    for y in 0..<h {
        let n = fread(base.advanced(by: y * stride), 1, w * 8, stdin)
        if n != w * 8 { if n == 0 && y == 0 { return false }; fail("The input ended in the middle of a frame") }
    }
    return true
}
func writeFrame(_ b: CVPixelBuffer) {
    CVPixelBufferLockBaseAddress(b, .readOnly)
    defer { CVPixelBufferUnlockBaseAddress(b, .readOnly) }
    let base = CVPixelBufferGetBaseAddress(b)!, stride = CVPixelBufferGetBytesPerRow(b), row = CVPixelBufferGetWidth(b) * 8
    for y in 0..<CVPixelBufferGetHeight(b) where fwrite(base.advanced(by: y * stride), 1, row, stdout) != row { fail("Could not write a frame") }
    fflush(stdout)
}

@available(macOS 26.0, *)
func run() async {
    guard VTSuperResolutionScalerConfiguration.isSupported, let config = VTSuperResolutionScalerConfiguration(
        frameWidth: w, frameHeight: h, scaleFactor: 4, inputType: .video, usePrecomputedFlow: false,
        qualityPrioritization: .normal, revision: .revision1) else { fail("This Mac can't upscale \(w)x\(h) video") }
    guard config.configurationModelStatus == .ready else { fail("Apple's upscaling model isn't installed on this Mac yet") }
    let source = config.sourcePixelBufferAttributes.mapValues { $0 as Any }, target = config.destinationPixelBufferAttributes.mapValues { $0 as Any }
    let processor = VTFrameProcessor()
    do { try processor.startSession(configuration: config) } catch { fail("The upscaler would not start: \(error)") }
    var before: VTFrameProcessorFrame?, beforeOut: VTFrameProcessorFrame?, index: Int64 = 0
    while true {
        let input = buffer(w, h, source)
        if !readFrame(input) { break }
        let output = buffer(w * 4, h * 4, target), at = CMTime(value: index, timescale: 30)
        guard let a = VTFrameProcessorFrame(buffer: input, presentationTimeStamp: at), let b = VTFrameProcessorFrame(buffer: output, presentationTimeStamp: at),
              let p = VTSuperResolutionScalerParameters(sourceFrame: a, previousFrame: before, previousOutputFrame: beforeOut, opticalFlow: nil,
                                                        submissionMode: .sequential, destinationFrame: b) else { fail("The upscaler refused frame \(index)") }
        do { _ = try await processor.process(parameters: p) } catch { fail("Upscaling failed on frame \(index): \(error)") }
        writeFrame(output)
        before = a; beforeOut = b; index += 1
    }
    processor.endSession()
    fflush(stdout)
    exit(0)
}
if #available(macOS 26.0, *) { Task { await run() } } else { fail("Upscaling needs macOS 26 or later") }
dispatchMain()
