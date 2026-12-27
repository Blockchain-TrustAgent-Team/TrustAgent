<script setup lang="ts">
import {ref} from 'vue'
import {attachmentAccept} from '../uploads'

const props=withDefaults(defineProps<{modelValue:File[],disabled?:boolean,maxFiles?:number}>(),{maxFiles:10})
const emit=defineEmits<{'update:modelValue':[files:File[]]}>()
const input=ref<HTMLInputElement>()
const error=ref('')

function select(event:Event){
  const target=event.target as HTMLInputElement
  const next=[...props.modelValue]
  for(const file of Array.from(target.files||[])){
    if(!next.some(f=>f.name===file.name&&f.size===file.size&&f.lastModified===file.lastModified))next.push(file)
  }
  // 选择器只负责添加；实际列表独立维护，移除后也能重新选择同一文件。
  target.value=''
  if(next.length>props.maxFiles){error.value='附件合计最多 10 份，请先移除不需要的文件';return}
  error.value=''
  emit('update:modelValue',next)
}
function remove(index:number){
  error.value=''
  emit('update:modelValue',props.modelValue.filter((_,i)=>i!==index))
}
</script>

<template>
<div class="attachment-picker">
  <input ref="input" type="file" hidden style="display:none" multiple :accept="attachmentAccept" :disabled="disabled" aria-label="选择附件" @change="select"/>
  <button type="button" class="lite" :disabled="disabled" @click="input?.click()">选择文件</button>
  <small v-if="!modelValue.length">未选择附件</small>
  <div v-for="(file,index) in modelValue" :key="index" class="row">
    <span>{{file.name}}</span>
    <button type="button" class="link" :disabled="disabled" :aria-label="'移除附件 '+file.name" @click="remove(index)">移除</button>
  </div>
  <p v-if="error" role="alert">{{error}}</p>
</div>
</template>
