import AppKit
import Foundation
import Vision

func detect(url: URL) -> [String: Any] {
    guard let image = NSImage(contentsOf: url),
          let tiff = image.tiffRepresentation,
          let bitmap = NSBitmapImageRep(data: tiff),
          let cg = bitmap.cgImage
    else {
        return ["file": url.lastPathComponent, "width": 0, "height": 0, "faces": [], "humans": [], "hands": []]
    }
    let width = Double(cg.width)
    let height = Double(cg.height)
    func boxes(from observations: [VNDetectedObjectObservation]) -> [[String: Double]] {
        observations.map { obs in
            let r = obs.boundingBox
            return [
                "x": r.origin.x * width,
                "y": (1.0 - r.origin.y - r.height) * height,
                "w": r.width * width,
                "h": r.height * height,
                "conf": Double(obs.confidence),
            ]
        }.sorted { ($0["w"]! * $0["h"]!) > ($1["w"]! * $1["h"]!) }
    }

    func meanY(_ region: VNFaceLandmarkRegion2D?) -> Double {
        guard let pts = region?.normalizedPoints, !pts.isEmpty else { return 0 }
        var sum = 0.0
        for p in pts { sum += Double(p.y) }
        return sum / Double(pts.count)
    }
    func spanY(_ region: VNFaceLandmarkRegion2D?) -> Double {
        guard let pts = region?.normalizedPoints, pts.count >= 2 else { return 0 }
        var lo = Double(pts[0].y)
        var hi = lo
        for p in pts {
            let y = Double(p.y)
            if y < lo { lo = y }
            if y > hi { hi = y }
        }
        return hi - lo
    }

    let faceReq = VNDetectFaceLandmarksRequest()
    let bodyReq = VNDetectHumanRectanglesRequest()
    let handReq = VNDetectHumanHandPoseRequest()
    handReq.maximumHandCount = 4
    let handler = VNImageRequestHandler(cgImage: cg, orientation: .up, options: [:])
    do {
        try handler.perform([faceReq, bodyReq, handReq])
    } catch {
        return ["file": url.lastPathComponent, "width": width, "height": height, "faces": [], "humans": [], "hands": []]
    }
    var hands: [[String: Double]] = []
    for obs in handReq.results ?? [] {
        guard let pts = try? obs.recognizedPoints(.all) else { continue }
        var xs: [Double] = []
        var ys: [Double] = []
        for (_, point) in pts {
            if point.confidence < 0.3 { continue }
            xs.append(Double(point.location.x) * width)
            ys.append((1.0 - Double(point.location.y)) * height)
        }
        if xs.count < 4 { continue }
        let minX = xs.min() ?? 0
        let maxX = xs.max() ?? 0
        let minY = ys.min() ?? 0
        let maxY = ys.max() ?? 0
        hands.append([
            "x": minX,
            "y": minY,
            "w": max(8, maxX - minX),
            "h": max(8, maxY - minY),
            "conf": Double(obs.confidence),
        ])
    }
    hands.sort { ($0["w"]! * $0["h"]!) > ($1["w"]! * $1["h"]!) }
    let faces: [[String: Double]] = (faceReq.results ?? []).map { obs in
        let r = obs.boundingBox
        let marks = obs.landmarks
        let brow = (meanY(marks?.leftEyebrow) + meanY(marks?.rightEyebrow)) / 2
        let eye = (meanY(marks?.leftEye) + meanY(marks?.rightEye)) / 2
        return [
            "x": r.origin.x * width,
            "y": (1.0 - r.origin.y - r.height) * height,
            "w": r.width * width,
            "h": r.height * height,
            "conf": Double(obs.confidence),
            "open": spanY(marks?.innerLips),
            "brow": max(0, brow - eye),
            "yaw": abs(obs.yaw?.doubleValue ?? 0),
        ]
    }.sorted { ($0["w"]! * $0["h"]!) > ($1["w"]! * $1["h"]!) }
    return [
        "file": url.lastPathComponent,
        "width": width,
        "height": height,
        "faces": faces,
        "humans": boxes(from: bodyReq.results ?? []),
        "hands": hands,
    ]
}

var paths: [String] = Array(CommandLine.arguments.dropFirst())
if paths.isEmpty {
    fputs("usage: detect_faces <image> [image...]\n", stderr)
    exit(2)
}

var files: [URL] = []
for p in paths {
    let url = URL(fileURLWithPath: p)
    var isDir: ObjCBool = false
    if FileManager.default.fileExists(atPath: url.path, isDirectory: &isDir), isDir.boolValue {
        let kids = (try? FileManager.default.contentsOfDirectory(at: url, includingPropertiesForKeys: nil)) ?? []
        files += kids.filter { ["jpg", "jpeg", "png"].contains($0.pathExtension.lowercased()) }
            .sorted { $0.lastPathComponent < $1.lastPathComponent }
    } else {
        files.append(url)
    }
}

var rows: [[String: Any]] = []
for url in files {
    rows.append(detect(url: url))
}

let data = try! JSONSerialization.data(withJSONObject: rows, options: [])
FileHandle.standardOutput.write(data)
FileHandle.standardOutput.write(Data("\n".utf8))
