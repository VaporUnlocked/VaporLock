"""Actual fluid motion and full-resolution rendering, without capture or input."""
import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'ui'))
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication
from settings_208_style import VaporBackdrop,asset_path
from settings_208_vapor import fluid_coordinates,software_frame,source_image


class FluidVaporTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.application=QApplication.instance() or QApplication([])

    def test_motion_changes_the_shape_instead_of_translating_one_bitmap(self):
        changes=[]
        for point in ((0,0),(432,255),(800,400)):
            before=fluid_coordinates(*point,.4)
            after=fluid_coordinates(*point,1.4)
            changes.append(tuple(after[layer][axis]-before[layer][axis]
                                 for layer in range(2) for axis in range(2)))
        self.assertGreater(max(abs(a-b) for a,b in zip(changes[0],changes[1])),10)
        self.assertGreater(max(abs(a-b) for a,b in zip(changes[1],changes[2])),2)

    def test_software_fallback_keeps_native_resolution_and_full_source_detail(self):
        source=asset_path('vapor-reference.png')
        self.assertEqual(source_image(str(source)).size().toTuple(),(1584,880))
        for width,height in ((1920,1080),(1080,1920)):
            before=software_frame(source,width,height,.73,.4)
            after=software_frame(source,width,height,.73,1.7)
            self.assertEqual(before.size().toTuple(),(width,height))
            self.assertNotEqual(before,after)
            samples=[(x,y) for y in range(7,height,31) for x in range(7,width,31)]
            changed=sum(abs(before.pixelColor(x,y).blue()-after.pixelColor(x,y).blue())>4 for x,y in samples)
            self.assertGreater(changed/len(samples),.4)
        off=software_frame(source,1920,1080,0,2.)
        self.assertEqual(off.pixelColor(1400,730).name(),'#040d1f')

    def test_paused_headless_repaints_reuse_only_the_same_native_frame(self):
        backdrop=VaporBackdrop()
        backdrop.resize(1920,1080);backdrop.set_vapor_motion(False);backdrop.show()
        self.application.processEvents()
        original=backdrop._software_frame
        self.assertEqual(original.size().toTuple(),(1920,1080))
        with patch('settings_208_style.software_frame',side_effect=AssertionError('Unchanged phase rendered again')):
            backdrop.grab();backdrop.update();self.application.processEvents();backdrop.grab()
        backdrop._phase+=1.
        backdrop.grab()
        self.assertIsNot(backdrop._software_frame,original)
        backdrop.resize(1080,1920);self.application.processEvents();backdrop.grab()
        self.assertEqual(backdrop._software_frame.size().toTuple(),(1080,1920))
        backdrop.close();backdrop.deleteLater()

    @unittest.skipUnless(os.name=='nt','Native Windows OpenGL diagnostics')
    def test_production_gpu_shader_runs_offscreen_with_real_motion_and_pixel_fidelity(self):
        script=textwrap.dedent('''
            import json,math,sys
            from PySide6.QtCore import Qt
            from PySide6.QtGui import QImage
            from PySide6.QtWidgets import QApplication
            sys.path.insert(0,'ui')
            from settings_208_vapor import OffscreenFluidRenderer,fluid_coordinates,source_image
            app=QApplication([])
            source=source_image('assets/settings208/vapor-reference.png')
            def smoke(point):
                u,v=point
                if not 0<=u<1024 or not 0<=v<576:return 0.
                x=u/1024*source.width()-.5;y=v/576*source.height()-.5
                X,Y=math.floor(x),math.floor(y);a=x-X;b=y-Y
                def at(dx,dy):return source.pixelColor(max(0,min(source.width()-1,X+dx)),max(0,min(source.height()-1,Y+dy))).blue()
                return ((1-a)*at(0,0)+a*at(1,0))*(1-b)+((1-a)*at(0,1)+a*at(1,1))*b
            report=[]
            try:r=OffscreenFluidRenderer('assets/settings208/vapor-reference.png')
            except RuntimeError as error:
                print(json.dumps({'unavailable':str(error)}));sys.exit(77)
            with r:
                for width,height in ((1920,1080),(1080,1920)):
                    before=r.render(width,height,.4,.73)
                    after=r.render(width,height,1.7,.73)
                    samples=[(x,y) for y in range(17,height,47) for x in range(17,width,47)]
                    changed=sum(abs(before.pixelColor(x,y).blue()-after.pixelColor(x,y).blue())>4 for x,y in samples)/len(samples)
                    errors=[]
                    for x,y in samples[::17]:
                        points=fluid_coordinates((1-(x+.5)/width)*864,(y+.5)/height*510,.4)
                        A,B=(smoke(point)*.73 for point in points)
                        expected=[min(255,round(base+A*a+B*b)) for base,a,b in ((4,.24,.11),(13,.71,.29),(31,.94,.92))]
                        color=before.pixelColor(x,y)
                        errors.extend(abs(a-b) for a,b in zip(expected,(color.red(),color.green(),color.blue())))
                    small=r.render(864,510,.4,.73).scaled(width,height,Qt.AspectRatioMode.IgnoreAspectRatio,Qt.TransformationMode.SmoothTransformation)
                    detail=sum(abs(before.pixelColor(x,y).blue()-small.pixelColor(x,y).blue())>2 for x,y in samples)/len(samples)
                    off=r.render(width,height,2.,0)
                    report.append({'size':before.size().toTuple(),'changed':changed,'detail':detail,'pixel_error':max(errors),'off':off.pixelColor(width//2,height//2).name(),'gpu_ms':r.last_gpu_ms})
            print(json.dumps(report))
        ''')
        environment=dict(os.environ,QT_QPA_PLATFORM='windows')
        result=subprocess.run([sys.executable,'-c',script],cwd=ROOT,env=environment,
                              capture_output=True,text=True,timeout=45)
        if result.returncode==77:self.skipTest(json.loads(result.stdout)['unavailable'])
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        report=json.loads(result.stdout)
        for actual,size in zip(report,((1920,1080),(1080,1920))):
            self.assertEqual(actual['size'],list(size))
            self.assertGreater(actual['changed'],.4)
            self.assertGreater(actual['detail'],.03)
            self.assertLessEqual(actual['pixel_error'],3)
            self.assertEqual(actual['off'],'#040d1f')
            self.assertGreater(actual['gpu_ms'],0)


if __name__=='__main__':unittest.main()
