import {api} from './api/client'

export const attachmentAccept='.csv,.xlsx,.pdf,.txt,.md,.json,.png,.jpg,.jpeg'
const supported=/\.(csv|xlsx|pdf|txt|md|json|png|jpe?g)$/i

export async function uploadInputs(files:File[], uploaded:WeakMap<File,string>){
 if(files.length>10)throw Error('每个任务最多添加 10 份附件')
 for(const file of files){
  if(!file.size||file.size>16*1024**2||!supported.test(file.name))throw Error('附件格式不支持、为空或超过 16 MiB，请按页面说明选择文件')
 }
 const result:{file_id:string}[]=[]
 for(const file of files){
  if(!uploaded.has(file)){
   const form=new FormData()
   form.append('file',file)
   const saved=await api('/files',form)
   if(!saved.file_id)throw Error('上传未返回文件编号')
   uploaded.set(file,saved.file_id)
  }
  result.push({file_id:uploaded.get(file)!})
 }
 return result
}
