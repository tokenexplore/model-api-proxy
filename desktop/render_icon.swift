import AppKit

let output = URL(fileURLWithPath: CommandLine.arguments[1])
try FileManager.default.createDirectory(at: output, withIntermediateDirectories: true)
for size in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let pixels = size * scale
        let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels, bitsPerSample: 8,
                                      samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
        let transform = NSAffineTransform()
        transform.scale(by: CGFloat(pixels) / 1024)
        transform.concat()
        let background = NSBezierPath(roundedRect: NSRect(x: 38, y: 38, width: 948, height: 948), xRadius: 210, yRadius: 210)
        NSGradient(starting: NSColor(red: 0.10, green: 0.20, blue: 0.19, alpha: 1), ending: NSColor(red: 0.04, green: 0.07, blue: 0.08, alpha: 1))!.draw(in: background, angle: -60)
        let mint = NSColor(red: 0.48, green: 0.91, blue: 0.77, alpha: 1)
        let line = NSBezierPath()
        line.move(to: NSPoint(x: 512, y: 280)); line.line(to: NSPoint(x: 512, y: 500))
        line.move(to: NSPoint(x: 512, y: 500)); line.line(to: NSPoint(x: 300, y: 720))
        line.move(to: NSPoint(x: 512, y: 500)); line.line(to: NSPoint(x: 724, y: 720))
        line.lineWidth = 48; line.lineCapStyle = .round; mint.setStroke(); line.stroke()
        for point in [NSPoint(x: 300, y: 720), NSPoint(x: 724, y: 720), NSPoint(x: 512, y: 280)] {
            mint.setFill()
            NSBezierPath(ovalIn: NSRect(x: point.x - 65, y: point.y - 65, width: 130, height: 130)).fill()
            NSColor(red: 0.08, green: 0.15, blue: 0.15, alpha: 1).setFill()
            NSBezierPath(ovalIn: NSRect(x: point.x - 26, y: point.y - 26, width: 52, height: 52)).fill()
        }
        NSGraphicsContext.restoreGraphicsState()
        let suffix = scale == 2 ? "@2x" : ""
        try bitmap.representation(using: .png, properties: [:])!.write(to: output.appendingPathComponent("icon_\(size)x\(size)\(suffix).png"))
    }
}
