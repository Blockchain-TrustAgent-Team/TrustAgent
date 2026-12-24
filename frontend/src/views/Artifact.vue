<script setup lang="ts">
import {ref,onUnmounted} from 'vue'
import {Document,Picture,Grid} from '@element-plus/icons-vue'
import {api,segment,sample,type Row} from '../api/client'
import {artifactName,label} from '../display'
import CodeId from './CodeId.vue'
defineProps<{a:Row,checkable?:boolean,checked?:boolean}>()
defineEmits<{toggle:[],trace:[id:string]}>()
const busy=ref(false)
async function run(fn:()=>Promise<void>){
 if(busy.value)return
 busy.value=true
 try{await fn()}catch(e){verification.value=(e as Error).message}finally{busy.value=false}
}
const verification=ref('')
async function verify(a:Row,input:HTMLInputElement){
  const file=input.files?.[0]
  if(!file)return
  input.value=''
  verification.value=''
  if(file.size>20*1024**2)throw Error('核验文件不可超过 20 MB')
  const data=new FormData()
  data.append('file',file)
  data.append('artifact_id',a.artifact_id)
  data.append('version',String(a.version))
  const result=await api('/evidence/verify',data)
  verification.value=result.matched===true?'核验通过：所选文件与链上存证一致。':'核验不一致：所选文件与链上存证不同，请检查文件及版本。'
}
const preview=ref<HTMLDialogElement>()
const content=ref('')
const image=ref('')
function release(){
 if(image.value)URL.revokeObjectURL(image.value)
 image.value=content.value=''
}
onUnmounted(release)
async function show(a:Row){
 release()
 verification.value=''
 const file:Blob=await api('/files/'+segment(a.file_id)+'/download',undefined,'GET',true)
 if(file.size>2*1024**2)throw Error('预览仅限 2 MB 以内，请下载查看')
 if(/\.png$/i.test(a.filename)){
  const header=new DataView(await file.slice(0,24).arrayBuffer())
  if(header.byteLength<24||header.getUint32(0)!==0x89504e47||header.getUint32(4)!==0x0d0a1a0a||
    header.getUint32(16)*header.getUint32(20)>12000000)throw Error('图像格式或尺寸不支持预览')
  image.value=URL.createObjectURL(file.slice(0,file.size,'image/png'))
 }else content.value=await file.text()
 preview.value?.showModal()
}
async function download(a:Row){
  const blob=await api('/files/'+segment(a.file_id)+'/download',undefined,'GET',true)
  const link=document.createElement('a')
  link.href=URL.createObjectURL(blob)
  link.download=sample?'样例说明.txt':(a.filename||a.file_id).replace(/[\\/]/g,'_')
  link.click()
  setTimeout(()=>URL.revokeObjectURL(link.href),30000)
}
</script>
<template>
<article class="file">
 <div class="row">
 <label class="file-title">
 <input v-if="checkable" type="checkbox" :checked="checked" @change="$emit('toggle')">
 <component :is="a.kind==='chart'?Picture:/xlsx|csv/.test(a.filename)?Grid:Document"/>
 <span><b>{{artifactName(a)}}</b>　第 {{a.version}} 版
 <small>{{a.filename||'文件名未提供'}}<template v-if="a.agent_name"> · {{a.agent_name}}</template></small></span>
 </label>
 <span>{{sample?'样例存证':a.evidence_status==='VALID'||a.tx_status==='VALID'?'已存证':a.evidence_status?label('tx',a.evidence_status):'存证待核实'}}</span>
 <button v-if="!sample&&a.file_id&&/\.(txt|md|csv|json|png)$/i.test(a.filename)" class="link" :disabled="busy" @click="run(()=>show(a))">预览</button>
 <dialog ref="preview" class="escrow preview" aria-label="文件预览" @close="release">
 <div class="row"><b>{{a.filename}}</b><button class="lite" @click="preview?.close()">关闭</button></div>
 <img v-if="image" :src="image" :alt="artifactName(a)"><pre v-else>{{content}}</pre>
 </dialog>
 <button v-if="a.file_id" type="button" class="lite" :disabled="busy" @click="run(()=>download(a))">{{busy?'处理中…':'下载'}}</button>
 </div>
 <details><summary>查看链上存证与文件核验</summary>
 <p>文件摘要相当于文件的指纹。选择下载的副本进行核验，可检查它是否与存证版本一致。</p>
 <div class="proof-fields"><CodeId :value="a.artifact_id" title="成果编号"/>
 <CodeId :value="a.sha256" title="文件指纹（SHA-256）"/>
 <CodeId :value="a.tx_id" title="链上交易编号"/></div>
 <button type="button" class="link" v-if="a.tx_id" @click="$emit('trace',a.tx_id)">查看存证交易</button>
 <div v-if="!sample" class="file-check"><label>检查下载的文件是否一致（可选）<input type="file" :disabled="busy" @change="run(verify.bind(null,a,$event.target as HTMLInputElement))"></label><small>选择这份成果的本地文件后自动核验；只检查文件是否一致，不会替换成果或提交验收。</small></div>
 </details><p v-if="verification" role="status">{{verification}}</p>
</article>
</template>
