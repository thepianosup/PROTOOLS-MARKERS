#!/usr/bin/env python3
"""Create a nice icon for the Marker Analysis Tool."""

from PIL import Image, ImageDraw, ImageFont
import os

def create_marker_icon(size=1024):
    """Create a professional-looking marker icon."""
    # Create image with rounded corners background
    img = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    
    # Background gradient effect - purple/blue Pro Tools style
    margin = int(size * 0.05)
    
    # Main background with gradient
    draw.rounded_rectangle(
        [margin, margin, size - margin, size - margin],
        radius=max(int(size * 0.15), 10),
        fill=(120, 80, 200, 255)
    )
    
    # Add some depth with a lighter overlay
    overlay_margin = int(size * 0.1)
    if overlay_margin < size // 2:
        draw.rounded_rectangle(
            [overlay_margin, overlay_margin, size - overlay_margin, int(size * 0.4)],
            radius=max(int(size * 0.1), 5),
            fill=(160, 120, 230, 80)
        )
    
    # Draw marker symbol (location pin style)
    center_x = size // 2
    center_y = int(size * 0.45)
    marker_size = int(size * 0.35)
    
    # Outer marker shape
    points = [
        (center_x, center_y - marker_size),  # top
        (center_x + marker_size // 2, center_y),  # right
        (center_x, center_y + marker_size),  # bottom point
        (center_x - marker_size // 2, center_y),  # left
    ]
    draw.polygon(points, fill=(255, 255, 255, 255))
    
    # Inner circle (hole in marker)
    circle_radius = int(marker_size * 0.3)
    draw.ellipse(
        [center_x - circle_radius, center_y - marker_size // 3 - circle_radius,
         center_x + circle_radius, center_y - marker_size // 3 + circle_radius],
        fill=(120, 80, 200, 255)
    )
    
    # Add small stars/markers at bottom to indicate multiple markers
    star_y = int(size * 0.75)
    star_size = int(size * 0.05)
    for i in range(3):
        star_x = center_x + (i - 1) * int(size * 0.12)
        draw.ellipse(
            [star_x - star_size, star_y - star_size, star_x + star_size, star_y + star_size],
            fill=(255, 255, 255, 255)
        )
    
    return img

# Create icon at different sizes for .icns
output_dir = "/Users/bartosz/Documents/SKRYPTY/PROGRAMY/PROTOOLS MARKERS"
sizes = [16, 32, 64, 128, 256, 512, 1024]

print("Creating icon images...")
for size in sizes:
    icon = create_marker_icon(size)
    icon.save(os.path.join(output_dir, f"icon_{size}.png"))
    print(f"  Created {size}x{size} icon")

# Create iconset directory for macOS
iconset_dir = os.path.join(output_dir, "AppIcon.iconset")
os.makedirs(iconset_dir, exist_ok=True)

# Copy files to iconset with proper naming
mappings = [
    (16, "icon_16x16.png"),
    (32, "icon_16x16@2x.png"),
    (32, "icon_32x32.png"),
    (64, "icon_32x32@2x.png"),
    (128, "icon_128x128.png"),
    (256, "icon_128x128@2x.png"),
    (256, "icon_256x256.png"),
    (512, "icon_256x256@2x.png"),
    (512, "icon_512x512.png"),
    (1024, "icon_512x512@2x.png"),
]

print("\nCreating iconset...")
for size, filename in mappings:
    src = os.path.join(output_dir, f"icon_{size}.png")
    dst = os.path.join(iconset_dir, filename)
    icon = Image.open(src)
    icon.save(dst)
    print(f"  Added {filename}")

print("\nIconset created at:", iconset_dir)
print("Now run: iconutil -c icns AppIcon.iconset")
