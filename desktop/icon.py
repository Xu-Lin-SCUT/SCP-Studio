from PIL import Image, ImageDraw
image = Image.new('RGBA', (256, 256))
d = ImageDraw.Draw(image)
d.rounded_rectangle((0, 0, 255, 255), 58, fill='#0a9086')
for x, y, r in [(106, 98, 52), (166, 160, 36), (85, 178, 17)]:
    d.ellipse((x-r, y-r, x+r, y+r), fill='#ffffff')
    if r > 30:
        d.ellipse((x-r*.5, y-r*.5, x+r*.5, y+r*.5), fill='#0a9086')
image.save('desktop/studio.ico')
