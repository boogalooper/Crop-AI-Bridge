from pathlib import Path
import numpy as np
import cv2
from geometry import portrait_bottom
ROOT=Path(__file__).resolve().parents[1]

class Detector:
    def __init__(self,threads=4):
        import onnxruntime as ort
        opts=ort.SessionOptions(); opts.intra_op_num_threads=threads
        opts.inter_op_num_threads=1
        opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
        opts.add_session_config_entry("session.inter_op.allow_spinning", "0")
        model=str(ROOT/'models'/'yolox_s.onnx')
        self.session=ort.InferenceSession(model,sess_options=opts,providers=['CPUExecutionProvider'])
        self.provider=self.session.get_providers()[0]
        if self.provider != 'CPUExecutionProvider':
            raise RuntimeError('Unexpected inference provider: '+self.provider)
        self.input=self.session.get_inputs()[0].name
        self.preview_pose=None
        self.pose=None
        self.face=None
        self.grid=np.concatenate([np.stack(np.meshgrid(np.arange(640//s),np.arange(640//s)),axis=-1).reshape(-1,2) for s in (8,16,32)])
        self.strides=np.concatenate([np.full(((640//s)**2,1),s) for s in (8,16,32)])
    def close(self):
        if self.pose is not None: self.pose.close()
        if self.face is not None: self.face.close()
    def people(self,rgb,threshold=.25):
        h,w=rgb.shape[:2]; scale=min(640/w,640/h)
        rw,rh=max(1,int(w*scale)),max(1,int(h*scale))
        canvas=np.full((640,640,3),114,dtype=np.uint8)
        canvas[:rh,:rw]=cv2.resize(rgb,(rw,rh),interpolation=cv2.INTER_LINEAR)[:,:,::-1]
        inp=np.ascontiguousarray(canvas.transpose(2,0,1)[None],dtype=np.float32)
        p=self.session.run(None,{self.input:inp})[0][0].copy()
        if p.shape!=(8400,85): raise RuntimeError(f'Unexpected YOLOX output: {p.shape}')
        p[:,:2]=(p[:,:2]+self.grid)*self.strides
        p[:,2:4]=np.exp(np.clip(p[:,2:4],-20,20))*self.strides
        score=p[:,4]*p[:,5]
        selected=(score>=threshold)&np.isfinite(p[:,:6]).all(axis=1)
        p=p[selected]; score=score[selected]
        if not len(p): return []
        left=(p[:,:2]-p[:,2:4]/2)/[rw/w,rh/h]; right=(p[:,:2]+p[:,2:4]/2)/[rw/w,rh/h]
        left=np.clip(left,[0,0],[w,h]); right=np.clip(right,[0,0],[w,h]); wh=right-left
        valid=(wh[:,0]>=4)&(wh[:,1]>=4)
        left,right,wh,score=left[valid],right[valid],wh[valid],score[valid]
        if not len(score): return []
        idx=cv2.dnn.NMSBoxes(np.column_stack([left,wh]).tolist(),score.tolist(),threshold,.55)
        return [tuple(map(float,(*left[i],*right[i]))) for i in np.asarray(idx).reshape(-1)]
    def face_centers(self,rgb):
        import mediapipe as mp
        if self.face is None:
            self.face=mp.solutions.face_detection.FaceDetection(model_selection=1,min_detection_confidence=.45)
        h,w=rgb.shape[:2]
        centers=[]
        for detection in self.face.process(np.ascontiguousarray(rgb)).detections or []:
            b=detection.location_data.relative_bounding_box
            centers.append(((b.xmin+b.width/2)*w,(b.ymin+b.height/2)*h))
        return centers

    def face_count(self,rgb):
        return len(self.face_centers(rgb))

    def portrait(self,rgb,box,mode):
        # Only a preview detector receives a cache, scoped to one photo.
        cache=self.preview_pose
        if cache is None:
            data=self.pose_data(rgb,box)
        else:
            if 'data' not in cache: cache['data']=self.pose_data(rgb,box)
            data=cache['data']
        if data is None: return box,False
        points,mask,l,t=data
        cut=portrait_bottom(points,mode,box)
        if cut is None: return box,False
        h,w=rgb.shape[:2]; x0,y0,x1,y1=box
        region=mask[:max(1,int(cut-t))]
        if np.count_nonzero(region)<50: return box,False
        cols=np.flatnonzero(region.any(axis=0))
        first_row=int(region.any(axis=1).argmax())
        left=max(0,min(l+float(cols[0])-2,points[11][0],points[12][0]))
        right=min(w,max(l+float(cols[-1])+3,points[11][0],points[12][0]))
        if right-left<.25*(x1-x0): return box,False
        return (left,max(0,min(y0,t+first_row-2)),right,cut),True

    def pose_data(self,rgb,box):
        import mediapipe as mp
        if self.pose is None:
            opts=mp.tasks.vision.PoseLandmarkerOptions(base_options=mp.tasks.BaseOptions(model_asset_buffer=(ROOT/'models'/'pose_landmarker_lite.task').read_bytes()),running_mode=mp.tasks.vision.RunningMode.IMAGE,num_poses=1,output_segmentation_masks=True,min_pose_detection_confidence=.5,min_pose_presence_confidence=.5)
            self.pose=mp.tasks.vision.PoseLandmarker.create_from_options(opts)
        h,w=rgb.shape[:2]; x0,y0,x1,y1=box; dx=(x1-x0)*.15; dy=(y1-y0)*.15
        l,t=max(0,int(x0-dx)),max(0,int(y0-dy)); r,b=min(w,int(np.ceil(x1+dx))),min(h,int(np.ceil(y1+dy)))
        im=np.ascontiguousarray(rgb[t:b,l:r]); ih,iw=im.shape[:2]
        result=self.pose.detect(mp.Image(image_format=mp.ImageFormat.SRGB,data=im))
        if not result.pose_landmarks: return None
        points=[(l+p.x*iw,t+p.y*ih,min(p.visibility if p.visibility is not None else 0,p.presence if p.presence is not None else 0)) for p in result.pose_landmarks[0]]
        if not result.segmentation_masks: return None
        mask=result.segmentation_masks[0].numpy_view()
        if mask.ndim==3: mask=mask[:,:,0]
        if mask.shape!=(ih,iw): mask=cv2.resize(mask,(iw,ih))
        return points,mask>.5,l,t
