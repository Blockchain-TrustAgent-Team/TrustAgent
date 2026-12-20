<script setup lang="ts">
import {ref} from 'vue'
import {short} from '../display'
const props=defineProps<{value?:string,title?:string}>()
const result=ref('')
async function copy(){
 try{await navigator.clipboard.writeText(props.value!);result.value='已复制'}
 catch{result.value='请展开并手动复制';expanded.value=true}
 setTimeout(()=>result.value='',2000)
}
const expanded=ref(false)
</script>
<template><span v-if="value" class="codeid">{{title}}
<button type="button" class="link" :title="value" @click="expanded=!expanded">{{expanded?value:short(value)}}</button>
<button type="button" class="link" :aria-label="'复制'+(title||'编号')" @click="copy">{{result||'复制'}}</button></span></template>
