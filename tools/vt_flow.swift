import Foundation
import VideoToolbox
import CoreVideo
import CoreMedia
import Dispatch
import Darwin

func emit(_ value:[String:Any]) { let data=try! JSONSerialization.data(withJSONObject:value,options:[.sortedKeys]);print(String(data:data,encoding:.utf8)!) }
func failure(_ message:String)->NSError { NSError(domain:"studio.vt-flow",code:1,userInfo:[NSLocalizedDescriptionKey:message]) }
func rss()->UInt64 { var value=rusage();getrusage(RUSAGE_SELF,&value);return UInt64(max(0,value.ru_maxrss)) }
func attributes(_ values:[String:Any])->[String:Any] {
    var result:[String:Any]=[:]
    for (key,value) in values {
        if let numbers=value as? [NSNumber] { result[key]=numbers.map{$0.intValue} }
        else if let number=value as? NSNumber { result[key]=number.intValue }
        else if value is NSDictionary { result[key]=[String:Any]() }
        else { result[key]=String(describing:type(of:value)) }
    }
    return result
}
@available(macOS 15.4, *)
func configuration(_ width:Int,_ height:Int)->VTFrameRateConversionConfiguration? {
    VTFrameRateConversionConfiguration(frameWidth:width,frameHeight:height,usePrecomputedFlow:false,qualityPrioritization:.quality,revision:.revision1)
}
func allocate(_ w:Int,_ h:Int,_ attributes:[String:Any])->CVPixelBuffer? {
    var attrs=attributes;attrs[kCVPixelBufferIOSurfacePropertiesKey as String]=[String:Any]();attrs[kCVPixelBufferPixelFormatTypeKey as String]=kCVPixelFormatType_64RGBAHalf
    var buffer:CVPixelBuffer?
    guard CVPixelBufferCreate(kCFAllocatorDefault,w,h,kCVPixelFormatType_64RGBAHalf,attrs as CFDictionary,&buffer)==kCVReturnSuccess,let value=buffer else { return nil }
    CVBufferSetAttachment(value,kCVImageBufferColorPrimariesKey,kCVImageBufferColorPrimaries_ITU_R_709_2,.shouldPropagate)
    CVBufferSetAttachment(value,kCVImageBufferTransferFunctionKey,kCVImageBufferTransferFunction_Linear,.shouldPropagate)
    return value
}
func readFrame(_ file:FileHandle,_ w:Int,_ h:Int,_ attributes:[String:Any])throws->CVPixelBuffer {
    let size=w*h*8;var bytes=Data();bytes.reserveCapacity(size)
    while bytes.count<size { guard let next=try file.read(upToCount:size-bytes.count),!next.isEmpty else { throw failure("Missing raw source frame") };bytes.append(next) }
    guard let buffer=allocate(w,h,attributes),CVPixelBufferLockBaseAddress(buffer,[])==kCVReturnSuccess else { throw failure("Cannot allocate/lock IOSurface source") }
    defer { CVPixelBufferUnlockBaseAddress(buffer,[]) }
    try bytes.withUnsafeBytes { (raw:UnsafeRawBufferPointer) in
        guard let address=raw.baseAddress else { throw failure("Missing raw input") };var offset=0
        guard let base=CVPixelBufferGetBaseAddress(buffer) else { throw failure("Missing RGBA half plane") }
        let stride=CVPixelBufferGetBytesPerRow(buffer)
        for y in 0..<h { memcpy(base.advanced(by:y*stride),address.advanced(by:offset),w*8);offset+=w*8 }
    }
    return buffer
}
func writeFrame(_ file:FileHandle,_ buffer:CVPixelBuffer,_ w:Int,_ h:Int)throws {
    guard CVPixelBufferGetPixelFormatType(buffer)==kCVPixelFormatType_64RGBAHalf,CVPixelBufferGetWidth(buffer)==w,CVPixelBufferGetHeight(buffer)==h,CVPixelBufferLockBaseAddress(buffer,.readOnly)==kCVReturnSuccess else { throw failure("Invalid RGBA half destination") }
    defer { CVPixelBufferUnlockBaseAddress(buffer,.readOnly) }
    guard let base=CVPixelBufferGetBaseAddress(buffer) else { throw failure("Missing RGBA half destination") }
    let stride=CVPixelBufferGetBytesPerRow(buffer)
    for y in 0..<h { try file.write(contentsOf:Data(bytes:base.advanced(by:y*stride),count:w*8)) }
}
@available(macOS 15.4, *)
func run(_ args:[String])async throws {
    let probing=args.first=="--probe"
    let w=probing ? (args.count==3 ? Int(args[1]) ?? 0 : 540) : (args.count==10 ? Int(args[3]) ?? 0 : 0)
    let h=probing ? (args.count==3 ? Int(args[2]) ?? 0 : 960) : (args.count==10 ? Int(args[4]) ?? 0 : 0)
    guard w>=64,h>=64,w<=1920,h<=1920,w*h<=2_073_600,w%2==0,h%2==0 else { throw failure("VT flow profile needs even 64..1920 sides and <=2,073,600 pixels") }
    let supported=VTFrameRateConversionConfiguration.isSupported
    let config=configuration(w,h)
    let formats=config?.supportedPixelFormats ?? []
    let metadata:[String:Any]=["processor_supported":supported,"configuration_created":config != nil,"size":[w,h],"supported_pixel_formats":formats,
        "revision":1,"quality":"quality","use_precomputed_flow":false,"transport":"raw linear BT.709 RGBA half-float; lossless codec cache",
        "source_attributes":attributes(config?.sourcePixelBufferAttributes.mapValues{$0 as Any} ?? [:]),"destination_attributes":attributes(config?.destinationPixelBufferAttributes.mapValues{$0 as Any} ?? [:]),
        "os_build":ProcessInfo.processInfo.operatingSystemVersionString,"model_asset_revision":NSNull()]
    if probing { emit(["status":"probe-only","metadata":metadata,"native_processing":false]);return }
    guard args.count==10,args[0]=="run",let inputs=Int(args[5]),let outputs=Int(args[6]),let numerator=Int(args[7]),let denominator=Int(args[8]),let fps=Int32(args[9]),inputs>=2,inputs<=122,outputs>=2,outputs<=120,numerator>0,numerator<denominator,denominator<=1_000_000,numerator*4>=denominator,fps>0,fps<=120 else { throw failure("Invalid bounded VT flow request") }
    guard supported,let config=config,formats.contains(kCVPixelFormatType_64RGBAHalf) else { throw failure("VT frame-rate conversion / RGBA half unavailable; no fallback") }
    let source=try FileHandle(forReadingFrom:URL(fileURLWithPath:args[1]));defer { try? source.close() }
    guard FileManager.default.createFile(atPath:args[2],contents:nil) else { throw failure("Cannot create output raw file") }
    let output=try FileHandle(forWritingTo:URL(fileURLWithPath:args[2]));defer { try? output.close() }
    let processor=VTFrameProcessor()
    do { try processor.startSession(configuration:config) }
    catch { throw failure("VTFrameProcessor.startSession failed: "+String(describing:error)) }
    defer { processor.endSession() }
    let srcAttrs=config.sourcePixelBufferAttributes.mapValues { $0 as Any };let dstAttrs=config.destinationPixelBufferAttributes.mapValues { $0 as Any }
    var current=try readFrame(source,w,h,srcAttrs);var next=try readFrame(source,w,h,srcAttrs);var index=0;var interpolated=0
    for outIndex in 0..<outputs {
        let ticks=outIndex*numerator;let target=ticks/denominator;let phase=Float(ticks%denominator)/Float(denominator)
        while index<target { current=next;next=try readFrame(source,w,h,srcAttrs);index+=1 }
        if ticks%denominator==0 { try writeFrame(output,current,w,h) }
        else {
            guard let destination=allocate(w,h,dstAttrs),let a=VTFrameProcessorFrame(buffer:current,presentationTimeStamp:CMTime(value:Int64(index),timescale:fps)),let b=VTFrameProcessorFrame(buffer:next,presentationTimeStamp:CMTime(value:Int64(index+1),timescale:fps)),let dest=VTFrameProcessorFrame(buffer:destination,presentationTimeStamp:CMTime(value:Int64(ticks),timescale:Int32(denominator)*fps)),let parameters=VTFrameRateConversionParameters(sourceFrame:a,nextFrame:b,opticalFlow:nil,interpolationPhase:[phase],submissionMode:.random,destinationFrames:[dest]) else { throw failure("Cannot allocate VT processing parameters") }
            let _:Void=try await withCheckedThrowingContinuation { continuation in
                processor.process(parameters:parameters) { _,error in
                    if let error=error { continuation.resume(throwing:error) } else { continuation.resume(returning:()) }
                }
            }
            try writeFrame(output,destination,w,h);interpolated+=1
        }
        if rss()>2*1024*1024*1024 { throw failure("VT flow helper exceeds post-frame 2 GiB RSS budget") }
    }
    emit(["status":"processed","metadata":metadata,"frames":outputs,"interpolated_frames":interpolated,"peak_rss_bytes":rss()])
}
Task {
    do {
        if #available(macOS 15.4, *) { try await run(Array(CommandLine.arguments.dropFirst())) }
        else { throw failure("VT flow requires macOS 15.4+") }
        exit(0)
    } catch { emit(["status":"error","message":String(describing:error)]);exit(1) }
}
dispatchMain()
