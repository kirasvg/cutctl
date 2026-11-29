import Foundation
import FoundationModels

func planSchema() throws -> GenerationSchema {
    let target = DynamicGenerationSchema.Property(name:"target",schema:.init(type:String.self))
    let roll = DynamicGenerationSchema(name:"RollStep", properties:[
        .init(name:"kind",schema:.init(name:"RollKind",anyOf:["roll"])),
        target,
        .init(name:"previous",schema:.init(type:String.self)),
        .init(name:"deltaFrames",schema:.init(type:Int.self,guides:[.range(-10...10)]))])
    let keyframe = DynamicGenerationSchema(name:"KeyframeStep", properties:[
        .init(name:"kind",schema:.init(name:"KeyframeKind",anyOf:["keyframe_add"])),
        target,
        .init(name:"frame",schema:.init(type:Int.self,guides:[.range(0...29)])),
        .init(name:"value",schema:.init(type:Double.self,guides:[.range(0...4)]))])
    let text = DynamicGenerationSchema(name:"TextStep", properties:[
        .init(name:"kind",schema:.init(name:"TextKind",anyOf:["text_edit"])),
        target,
        .init(name:"text",schema:.init(type:String.self))])
    let step = DynamicGenerationSchema(name:"Step", anyOf:[roll,keyframe,text])
    return try GenerationSchema(root:.init(name:"Plan",properties:[
        .init(name:"decision",schema:.init(name:"Decision",anyOf:["proposal","blocked"])),
        .init(name:"steps",schema:.init(arrayOf:step,minimumElements:0,maximumElements:6)),
        .init(name:"explanation",schema:.init(type:String.self))]),dependencies:[])
}
func emit(_ value: [String: Any]) {
    if let data = try? JSONSerialization.data(withJSONObject: value, options: [.sortedKeys]), let text = String(data: data, encoding: .utf8) { print(text) }
}
@main struct Main {
    static func main() async {
        if CommandLine.arguments.contains("--schema") {
            do { let data = try JSONEncoder().encode(planSchema()); let obj = try JSONSerialization.jsonObject(with:data); emit(["status":"schema-ready","schema":obj,"model_called":false]) }
            catch { emit(["status":"schema-error","message":String(describing:error),"model_called":false]) };return
        }
        let available = SystemLanguageModel.default.availability
        if CommandLine.arguments.contains("--probe") {
            emit(["schema":"studio.apple-plan/1", "status":available == .available ? "available" : "unavailable", "availability":String(describing:available), "model_called":false]);return
        }
        guard available == .available else { emit(["status":"unavailable","availability":String(describing:available),"model_called":false]);return }
        var called = false
        do {
            guard CommandLine.arguments.count == 2 else { throw NSError(domain:"studio.apple-plan",code:1,userInfo:[NSLocalizedDescriptionKey:"one compact prompt JSON path required"]) }
            let data = try Data(contentsOf: URL(fileURLWithPath:CommandLine.arguments[1]))
            guard data.count <= 8192, let request = try JSONSerialization.jsonObject(with:data) as? [String:Any], let prompt = request["prompt"] as? String, prompt.utf8.count <= 6500 else { emit(["status":"context_preflight","model_called":false]);return }
            let session = LanguageModelSession(instructions:"Propose only the requested bounded Studio operations. Preserve all other fields and protected shots. KEEP blocks all changes: return blocked and no steps, never invent approval. Return a concise structured plan, not tools or code.")
            let schema = try planSchema()
            called = true
            let response = try await session.respond(to:prompt, schema:schema, options:GenerationOptions(sampling:.greedy,temperature:0,maximumResponseTokens:900))
            let plan = try JSONSerialization.jsonObject(with:Data(response.content.jsonString.utf8))
            emit(["schema":"studio.apple-plan/1","status":"generated","model_called":true,"plan":plan])
        } catch let error as LanguageModelSession.GenerationError {
            let status: String
            switch error {
            case .guardrailViolation: status = "guardrail_refusal"
            case .refusal: status = "model_refusal"
            case .exceededContextWindowSize: status = "context_overflow"
            case .assetsUnavailable: status = "unavailable"
            case .rateLimited: status = "rate_limited"
            case .unsupportedLanguageOrLocale: status = "unsupported_locale"
            default: status = "generation_error"
            }
            emit(["status":status,"message":String(describing:error),"model_called":true])
        } catch { emit(["status":"adapter_error","message":String(describing:error),"model_called":called]) }
    }
}
