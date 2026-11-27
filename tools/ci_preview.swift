import Foundation
import CoreImage
import Metal
import Darwin

func failure(_ s:String)->NSError { NSError(domain:"studio.ci-preview",code:1,userInfo:[NSLocalizedDescriptionKey:s]) }
let input=FileHandle.standardInput, output=FileHandle.standardOutput
func emit(_ row:[String:Any]) throws { var d=try JSONSerialization.data(withJSONObject:row,options:[.sortedKeys]);d.append(10);try output.write(contentsOf:d) }
func readExact(_ n:Int) throws -> Data {
    var d=Data();d.reserveCapacity(n)
    while d.count<n { guard let b=try input.read(upToCount:n-d.count), !b.isEmpty else {throw failure("truncated frame")};d.append(b) }
    return d
}
func header() throws -> [String:Any]? {
    var d=Data()
    while true {
        guard let b=try input.read(upToCount:1), !b.isEmpty else {if d.isEmpty{return nil};throw failure("truncated header")}
        if b[0]==10 {break};d.append(b);if d.count>4096 {throw failure("oversized header")}
    }
    guard let row=try JSONSerialization.jsonObject(with:d) as? [String:Any] else {throw failure("invalid header")};return row
}
func rss()->UInt64 {var r=rusage();getrusage(RUSAGE_SELF,&r);return UInt64(max(0,r.ru_maxrss))}
do {
    guard let device=MTLCreateSystemDefaultDevice() else {throw failure("Metal device unavailable; no CPU substitution")}
    let context=CIContext(mtlDevice:device,options:[.workingColorSpace:NSNull(),.outputColorSpace:NSNull(),.workingFormat:NSNumber(value:CIFormat.RGBAf.rawValue),.cacheIntermediates:false])
    try emit(["status":"ready","backend":"core-image-metal","device":device.name,"registry_id":String(device.registryID),"low_power":device.isLowPower,"working_format":"RGBAf","colour_management":"disabled","alpha":"opaque premultiplied 1","peak_rss_bytes":rss()])
    var count=0
    while let row=try header() {
        count+=1;guard count<=300 else {throw failure("frame cap exceeded")}
        try autoreleasepool {
            guard let w=row["width"] as? Int,let h=row["height"] as? Int,let n=row["bytes"] as? Int,let exposure=row["exposure"] as? Double,
                  w>0,h>0,w<=960,h<=960,w*h<=540*960,n==w*h*16,exposure.isFinite,exposure>=0,exposure<=4 else {throw failure("invalid bounded frame request")}
            let raw=try readExact(n)
            let image=CIImage(bitmapData:raw,bytesPerRow:w*16,size:CGSize(width:w,height:h),format:.RGBAf,colorSpace:nil)
            let graded=image.applyingFilter("CIColorMatrix",parameters:["inputRVector":CIVector(x:exposure,y:0,z:0,w:0),"inputGVector":CIVector(x:0,y:exposure,z:0,w:0),"inputBVector":CIVector(x:0,y:0,z:exposure,w:0),"inputAVector":CIVector(x:0,y:0,z:0,w:1),"inputBiasVector":CIVector(x:0,y:0,z:0,w:0)])
                .applyingFilter("CIColorClamp",parameters:["inputMinComponents":CIVector(x:0,y:0,z:0,w:1),"inputMaxComponents":CIVector(x:1,y:1,z:1,w:1)])
            var result=Data(count:n);let start=ProcessInfo.processInfo.systemUptime
            result.withUnsafeMutableBytes { buffer in context.render(graded,toBitmap:buffer.baseAddress!,rowBytes:w*16,bounds:CGRect(x:0,y:0,width:w,height:h),format:.RGBAf,colorSpace:nil) }
            try emit(["status":"frame","bytes":n,"frame":count,"render_seconds":ProcessInfo.processInfo.systemUptime-start,"peak_rss_bytes":rss()]);try output.write(contentsOf:result)
        }
    }
} catch {
    try? emit(["status":"error","message":String(describing:error)])
    exit(1)
}
