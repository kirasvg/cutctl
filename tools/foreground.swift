import Foundation
import Vision
import CoreImage
import ImageIO
import UniformTypeIdentifiers
import Darwin

func emit(_ value:[String:Any]) {
    let data=try! JSONSerialization.data(withJSONObject:value,options:[.sortedKeys])
    print(String(data:data,encoding:.utf8)!)
}
func failure(_ message:String)->NSError { NSError(domain:"studio.foreground",code:1,userInfo:[NSLocalizedDescriptionKey:message]) }
func rss()->UInt64 { var info=rusage();getrusage(RUSAGE_SELF,&info);return UInt64(max(0,info.ru_maxrss)) }

if #available(macOS 14.0, *) {
    do {
        let args=Array(CommandLine.arguments.dropFirst())
        let revision=VNGenerateForegroundInstanceMaskRequestRevision1
        guard VNGenerateForegroundInstanceMaskRequest.supportedRevisions.contains(revision) else { throw failure("Foreground revision 1 unsupported") }
        let profile:[String:Any]=["request":"VNGenerateForegroundInstanceMaskRequest","revision":revision,"selection":"allInstances union","orientation":"up; decoded output-aligned raster","empty":"valid transparent mask"]
        if args == ["--probe"] { emit(["status":"probe-only","profile":profile,"inference":false]);exit(0) }
        guard args.count >= 2 && args.count <= 17 else { throw failure("usage: foreground OUTDIR IMAGE... (1..16 frames)") }
        let output=URL(fileURLWithPath:args[0]);let context=CIContext(options:[.cacheIntermediates:false])
        var counts:[Int]=[]
        for path in args.dropFirst() {
            let count=try autoreleasepool { () throws -> Int in
                let url=URL(fileURLWithPath:path)
                guard let source=CGImageSourceCreateWithURL(url as CFURL,nil),let image=CGImageSourceCreateImageAtIndex(source,0,nil) else { throw failure("Cannot decode input") }
                guard image.width*image.height <= 2_073_600 else { throw failure("Foreground input exceeds bounded pixel profile") }
                let request=VNGenerateForegroundInstanceMaskRequest();request.revision=revision
                let handler=VNImageRequestHandler(cgImage:image,orientation:.up,options:[:]);try handler.perform([request])
                let observation=request.results?.first
                let count=observation?.allInstances.count ?? 0
                let mask:CIImage
                if count==0 {
                    mask=CIImage(color:.black).cropped(to:CGRect(x:0,y:0,width:image.width,height:image.height))
                } else {
                    let buffer=try observation!.generateScaledMaskForImage(forInstances:observation!.allInstances,from:handler)
                    mask=CIImage(cvPixelBuffer:buffer)
                }
                guard Int(mask.extent.width)==image.width && Int(mask.extent.height)==image.height else { throw failure("Foreground mask alignment mismatch") }
                try context.writePNGRepresentation(of:mask,to:output.appendingPathComponent(url.deletingPathExtension().lastPathComponent+".png"),format:.L8,colorSpace:CGColorSpaceCreateDeviceGray())
                return count
            }
            counts.append(count)
            guard rss() <= 2*1024*1024*1024 else { throw failure("Foreground helper exceeds 2 GiB RSS budget") }
        }
        emit(["status":"generated","profile":profile,"instance_counts":counts,"empty_indices":counts.enumerated().filter{$0.element==0}.map{$0.offset},"peak_rss_bytes":rss()])
    } catch { emit(["status":"error","message":String(describing:error)]);exit(1) }
} else { emit(["status":"error","message":"Foreground masks require macOS 14+"]);exit(1) }
