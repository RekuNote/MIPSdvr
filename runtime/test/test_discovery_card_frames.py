import io,unittest
from PIL import Image
from appearance_resources import transform_image,asset_role,ENCORE_ROOT,DISCOVERY_CARD_BORDER,DISCOVERY_CARD_BACKGROUND

def png(image):
    output=io.BytesIO();image.save(output,format='PNG');return output.getvalue()

class CardFrames(unittest.TestCase):
    def test_manual_side_cleanup_removes_beam_but_keeps_vertical_outline(self):
        image=Image.new('RGBA',(4,158))
        for y in range(158):
            for x,a in enumerate((15,30,72,134)):image.putpixel((x,y),(63,183,252,a))
        for y in range(76,83):
            for x in range(4):image.putpixel((x,y),(220,230,240,194))
        result=Image.open(io.BytesIO(transform_image(png(image),'discovery_card')))
        for y in range(158):
            for x,a in enumerate((15,30,72,134)):self.assertEqual(result.getpixel((x,y)),(*DISCOVERY_CARD_BORDER,a))

    def test_middle_backing_is_dark_with_grey_authored_top_bottom_borders(self):
        image=Image.new('RGBA',(180,158),(13,25,35,255))
        for x in range(180):
            image.putpixel((x,0),(183,228,254,134));image.putpixel((x,157),(137,211,253,72))
        result=Image.open(io.BytesIO(transform_image(png(image),'discovery_card')))
        self.assertEqual(result.getpixel((80,80)),(*DISCOVERY_CARD_BACKGROUND,255))
        self.assertEqual(result.getpixel((80,0)),(*DISCOVERY_CARD_BORDER,134));self.assertEqual(result.getpixel((80,157)),(*DISCOVERY_CARD_BORDER,72))

    def test_only_named_original_card_textures_are_eligible(self):
        value=ENCORE_ROOT+'argon_image_discovery_bar_container_middle_180x158_any.png@180,158'
        self.assertEqual(asset_role('DISCOVERY_BAR_CELL_BACKGROUND_IMAGE_MIDDLE',value),'discovery_card')
        self.assertIsNone(asset_role('POSTER_ART',value))
        with self.assertRaises(ValueError):transform_image(png(Image.new('RGBA',(180,160))),'discovery_card')

if __name__=='__main__':unittest.main()
