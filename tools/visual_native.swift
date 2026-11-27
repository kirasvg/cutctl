import Foundation
import Vision
import ImageIO
import CryptoKit
import Darwin

func emit(_ value:[String:Any]) { let data=try! JSONSerialization.data(withJSONObject:value,options:[.sortedKeys]);print(String(data:data,encoding:.utf8)!) }
func failure(_ message:String)->NSError { NSError(domain:"studio.visual",code:1,userInfo:[NSLocalizedDescriptionKey:message]) }
func rss()->UInt64 { var info=rusage();getrusage(RUSAGE_SELF,&info);return UInt64(max(0,info.ru_maxrss)) }
func neighbours(_ count:Int,_ k:Int,_ distance:(Int,Int)throws->Float) rethrows -> [[(Int,Float)]] {
    var rows=Array(repeating:[(Int,Float)](),count:count)
    for i in 0..<count { for j in (i+1)..<count {
        let d=try distance(i,j)
        for (a,b) in [(i,j),(j,i)] { rows[a].append((b,d));rows[a].sort { $0.1 == $1.1 ? $0.0 < $1.0 : $0.1 < $1.1 };rows[a]=Array(rows[a].prefix(k)) }
    }}
    return rows
}
let args=Array(CommandLine.arguments.dropFirst())
do {
    if args == ["--selftest-neighbours"] {
        let positions:[Float]=[0,0,10]
        let rows=neighbours(3,1) { abs(positions[$0]-positions[$1]) }
        guard rows[0][0].0==1 && rows[0][0].1==0 && rows[1][0].0==0 && rows[2][0].0==0 else { throw failure("Top-k control failed") }
        emit(["status":"fixture-policy","cases":3,"native_inference":false]);exit(0)
    }
    var featureAvailable=false;var aestheticsAvailable=false
    if #available(macOS 14.0, *) { featureAvailable=VNGenerateImageFeaturePrintRequest.supportedRevisions.contains(2) }
    if #available(macOS 15.0, *) { aestheticsAvailable=VNCalculateImageAestheticsScoresRequest.supportedRevisions.contains(1) }
    let metadata:[String:Any]=["feature_available":featureAvailable,"aesthetics_available":aestheticsAvailable,
        "feature_revision":2,"aesthetics_revision":1,"feature_crop":"scaleFit","orientation":"up; pre-oriented 512x512 proxy",
        "os_build":ProcessInfo.processInfo.operatingSystemVersionString,"model_asset_revision":NSNull()]
    if args == ["--probe"] { emit(["status":"probe-only","metadata":metadata,"native_inference":false]);exit(0) }
    guard args.count>=3,let k=Int(args[1]),k>=1,k<=10,args.count<=66,["features","aesthetics"].contains(args[0]) else { throw failure("usage: visual_native features|aesthetics TOPK PROXY... (1..64)") }
    let paths=Array(args.dropFirst(2));let mode=args[0]
    var rows:[[String:Any]]=[];var prints:[Int:VNFeaturePrintObservation]=[:];var stopReason:String?=nil
    for (index,path) in paths.enumerated() {
        if let reason=stopReason { rows.append(["index":index,"status":"not-attempted","reason":"Previous request failed: "+reason]);continue }
        do {
            let row=try autoreleasepool { () throws -> [String:Any] in
                guard let source=CGImageSourceCreateWithURL(URL(fileURLWithPath:path) as CFURL,nil),let image=CGImageSourceCreateImageAtIndex(source,0,nil),image.width==512,image.height==512 else { throw failure("Expected a 512x512 proxy") }
                let handler=VNImageRequestHandler(cgImage:image,orientation:.up,options:[:])
                if mode=="features" {
                    guard featureAvailable else { throw failure("Feature-print revision 2 unavailable") }
                    let request=VNGenerateImageFeaturePrintRequest();request.revision=2;request.imageCropAndScaleOption = .scaleFit
                    try handler.perform([request]);guard let observation=request.results?.first else { throw failure("No feature-print observation") }
                    var own:Float=0;try observation.computeDistance(&own,to:observation)
                    guard own.isFinite && own>=0 else { throw failure("Invalid native self distance") }
                    prints[index]=observation
                    let digest=SHA256.hash(data:observation.data).map{String(format:"%02x",$0)}.joined()
                    return ["index":index,"status":"observed","self_distance":own,"feature_sha256":"sha256:"+digest,"element_count":observation.elementCount]
                }
                if #available(macOS 15.0, *) {
                    guard aestheticsAvailable else { throw failure("Aesthetics revision 1 unavailable") }
                    let request=VNCalculateImageAestheticsScoresRequest();request.revision=1
                    try handler.perform([request]);guard let observation=request.results?.first else { throw failure("No aesthetics observation") }
                    guard observation.overallScore.isFinite && (-1...1).contains(observation.overallScore) else { throw failure("Invalid native overallScore") }
                    return ["index":index,"status":"observed","overall_score":observation.overallScore,"is_utility":observation.isUtility]
                }
                throw failure("Aesthetics requires macOS 15+")
            }
            rows.append(row)
            if rss()>2*1024*1024*1024 { throw failure("Visual helper exceeds post-frame 2 GiB RSS budget") }
        } catch {
            // Fail the remaining batch explicitly; do not repeatedly invoke a broken model.
            if rows.count>index { rows.removeLast();prints.removeValue(forKey:index) }
            let reason=String(describing:error);stopReason=reason
            rows.append(["index":index,"status":"unavailable","reason":reason])
        }
    }
    if mode=="features" {
        let indices=prints.keys.sorted()
        let nearest=try neighbours(indices.count,k) { i,j in
            var d:Float=0;try prints[indices[i]]!.computeDistance(&d,to:prints[indices[j]]!)
            guard d.isFinite && d>=0 else { throw failure("Invalid native distance") };return d
        }
        for (i,index) in indices.enumerated() { rows[index]["neighbours"]=nearest[i].map { ["index":indices[$0.0],"distance":$0.1] } }
    }
    let known=rows.filter { $0["status"] as? String == "observed" }.count
    emit(["status":known==paths.count ? "observed" : known>0 ? "partial" : "unavailable","mode":mode,"metadata":metadata,"samples":rows,"peak_rss_bytes":rss()])
} catch { emit(["status":"error","message":String(describing:error)]);exit(1) }
