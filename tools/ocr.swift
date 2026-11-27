import Foundation
import Vision
import ImageIO

// usage: ocr <img1> <img2> ...
// Prints one JSON line per image: {"file", "lines": [{"text", "conf", "x0", "y0", "x1", "y1"}]}
// Boxes are fractions of the image with (0,0) at the top-left.
for path in CommandLine.arguments.dropFirst() {
    let url = URL(fileURLWithPath: path)
    var lines: [[String: Any]] = []
    var status = "decode-error"
    if let src = CGImageSourceCreateWithURL(url as CFURL, nil),
       let cg = CGImageSourceCreateImageAtIndex(src, 0, nil) {
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        req.minimumTextHeight = 0.012
        if #available(macOS 13.0, *) { req.automaticallyDetectsLanguage = true }
        let h = VNImageRequestHandler(cgImage: cg, options: [:])
        do {
            try h.perform([req])
            status = "ok"
        } catch {
            status = "vision-error"
        }
        for obs in req.results ?? [] {
            guard let top = obs.topCandidates(1).first else { continue }
            let b = obs.boundingBox
            lines.append(["text": top.string, "conf": Double(top.confidence),
                          "x0": Double(b.minX), "y0": Double(1 - b.maxY),
                          "x1": Double(b.maxX), "y1": Double(1 - b.minY)])
        }
    }
    let obj: [String: Any] = ["file": path, "lines": lines, "status": status]
    if let d = try? JSONSerialization.data(withJSONObject: obj), let s = String(data: d, encoding: .utf8) {
        print(s)
    }
}
