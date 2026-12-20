<script setup lang="ts">
import {label,type Domain} from '../display'
defineProps<{kind:Domain,value?:string}>()
</script>
<template><span class="badge" :data-state="value">{{label(kind,value)}}</span></template>
