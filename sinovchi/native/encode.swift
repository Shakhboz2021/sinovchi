// PNG kadrlar + WAV → H.264/AAC mp4. Ishlatish: encode <timeline.json> <out.mp4>
// timeline.json: {"fps": 30, "duration": 12.5, "width", "height", "wav": "…" | null, "frames": [{"png": "…", "t": 0.0}, …]}
import AVFoundation
import CoreGraphics
import Foundation
import ImageIO

struct Frame: Decodable { let png: String; let t: Double }
struct Timeline: Decodable { let fps: Int; let duration: Double; let width: Int; let height: Int; let wav: String?; let frames: [Frame] }

func die(_ m: String) -> Never { FileHandle.standardError.write((m + "\n").data(using: .utf8)!); exit(1) }

let a = CommandLine.arguments
guard a.count == 3, let raw = FileManager.default.contents(atPath: a[1]),
      let tl = try? JSONDecoder().decode(Timeline.self, from: raw), !tl.frames.isEmpty else { die("timeline o'qilmadi") }
let out = URL(fileURLWithPath: a[2])
try? FileManager.default.removeItem(at: out)
guard let writer = try? AVAssetWriter(outputURL: out, fileType: .mp4) else { die("mp4 ochilmadi") }
writer.shouldOptimizeForNetworkUse = true

let video = AVAssetWriterInput(mediaType: .video, outputSettings: [
    AVVideoCodecKey: AVVideoCodecType.h264, AVVideoWidthKey: tl.width, AVVideoHeightKey: tl.height,
    AVVideoCompressionPropertiesKey: [AVVideoAverageBitRateKey: 2_500_000, AVVideoMaxKeyFrameIntervalKey: tl.fps * 2]])
let adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: video, sourcePixelBufferAttributes: [
    kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
    kCVPixelBufferWidthKey as String: tl.width, kCVPixelBufferHeightKey as String: tl.height])
writer.add(video)

var audio: AVAssetWriterInput?
var reader: AVAssetReader?
var track: AVAssetReaderTrackOutput?
if let wav = tl.wav {
    let asset = AVURLAsset(url: URL(fileURLWithPath: wav))
    guard let src = asset.tracks(withMediaType: .audio).first, let r = try? AVAssetReader(asset: asset) else { die("wav o'qilmadi") }
    let o = AVAssetReaderTrackOutput(track: src, outputSettings: [AVFormatIDKey: kAudioFormatLinearPCM])
    r.add(o)
    let i = AVAssetWriterInput(mediaType: .audio, outputSettings: [
        AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: 48000, AVNumberOfChannelsKey: 1, AVEncoderBitRateKey: 96000])
    writer.add(i)
    (audio, reader, track) = (i, r, o)
}

func buffer(_ path: String) -> CVPixelBuffer {
    guard let s = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil),
          let img = CGImageSourceCreateImageAtIndex(s, 0, nil) else { die("kadr o'qilmadi: \(path)") }
    var pb: CVPixelBuffer?
    CVPixelBufferCreate(nil, tl.width, tl.height, kCVPixelFormatType_32BGRA,
                        [kCVPixelBufferIOSurfacePropertiesKey: [:]] as CFDictionary, &pb)
    guard let b = pb else { die("xotira yetmadi") }
    CVPixelBufferLockBaseAddress(b, [])
    let ctx = CGContext(data: CVPixelBufferGetBaseAddress(b), width: tl.width, height: tl.height, bitsPerComponent: 8,
                        bytesPerRow: CVPixelBufferGetBytesPerRow(b), space: CGColorSpace(name: CGColorSpace.sRGB)!,
                        bitmapInfo: CGImageAlphaInfo.premultipliedFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue)!
    ctx.draw(img, in: CGRect(x: 0, y: 0, width: tl.width, height: tl.height))
    CVPixelBufferUnlockBaseAddress(b, [])
    return b
}

guard writer.startWriting() else { die("yozish boshlanmadi: \(String(describing: writer.error))") }
writer.startSession(atSourceTime: .zero)
let group = DispatchGroup()
let total = Int((tl.duration * Double(tl.fps)).rounded(.up))
var n = 0, cur = -1
var pixels: CVPixelBuffer?
group.enter()
video.requestMediaDataWhenReady(on: DispatchQueue(label: "video")) {
    while video.isReadyForMoreMediaData {
        if n >= total { video.markAsFinished(); group.leave(); return }
        let t = Double(n) / Double(tl.fps)
        var want = max(cur, 0)
        while want + 1 < tl.frames.count && tl.frames[want + 1].t <= t + 0.0005 { want += 1 }
        if want != cur { pixels = buffer(tl.frames[want].png); cur = want }
        if !adaptor.append(pixels!, withPresentationTime: CMTime(value: CMTimeValue(n), timescale: CMTimeScale(tl.fps))) {
            die("kadr yozilmadi: \(String(describing: writer.error))")
        }
        n += 1
    }
}
if let audio, let reader, let track {
    reader.startReading()
    group.enter()
    audio.requestMediaDataWhenReady(on: DispatchQueue(label: "audio")) {
        while audio.isReadyForMoreMediaData {
            guard let s = track.copyNextSampleBuffer() else { audio.markAsFinished(); group.leave(); return }
            if !audio.append(s) { die("ovoz yozilmadi: \(String(describing: writer.error))") }
        }
    }
}
group.wait()
let sem = DispatchSemaphore(value: 0)
writer.finishWriting { sem.signal() }
sem.wait()
if writer.status != .completed { die("mp4 yakunlanmadi: \(String(describing: writer.error))") }
