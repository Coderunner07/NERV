// ocr IMAGE  - prints the text in the image, using Apple's on-device recognition
import Foundation
import Vision

let request = VNRecognizeTextRequest()
do {
    try VNImageRequestHandler(url: URL(fileURLWithPath: CommandLine.arguments[1])).perform([request])
} catch {
    FileHandle.standardError.write("\(error)\n".data(using: .utf8)!)
    exit(1)
}
for line in request.results ?? [] { print(line.topCandidates(1)[0].string) }
